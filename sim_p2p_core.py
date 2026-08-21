"""
sim_p2p_core.py — couche métier SIM / P2P partagée
===================================================
Une SEULE implémentation des appels Coupa SIM + P2P, utilisée par :
  - app.py                     (interface Streamlit)
  - bulk_update_sim.py         (CLI de mise a jour en masse)
  - cleanup_p2p_duplicates.py  (CLI de nettoyage des doublons)

Avant, app.py et bulk_update_sim.py portaient chacun leur version de ces
appels : ~285 lignes de logique dupliquee, qui divergeaient a chaque correctif.

Rappel du fonctionnement Coupa
------------------------------
Deux referentiels distincts :
  SIM  /api/supplier_information   fiche declarative d'onboarding
  P2P  /api/suppliers              fournisseur transactionnel (commandes, factures)

Coupa synchronise SIM -> P2P a la creation d'une tax registration, mais
PARTIELLEMENT : seules les tax regs `local=false` (la TVA) sont propagees.
SIREN et SIRET (`local=true`) restent cote SIM et doivent etre crees
explicitement dans le P2P.

Surtout, cette repousse est ASYNCHRONE : elle survient quelques secondes apres
une ecriture SIM et peut RECREER cote P2P des valeurs qu'on vient d'y
desactiver. L'ordre des operations est donc critique -- on ecrit le SIM
d'abord, puis on reconcilie le P2P en une seule passe
(reconcile_p2p_tax_regs). Nettoyer le P2P avant d'ecrire le SIM laisse la
synchronisation ressusciter l'ancien etat : c'est ce qui produisait les
doublons que cleanup_p2p_duplicates.py doit reparer.

AUTONOMIE VOLONTAIRE
--------------------
Ce module n'importe PAS coupa_common.py. C'est delibere : app.py est deploye
sur Render depuis un depot git dont la racine est ce dossier, alors que
coupa_common.py vit dans le dossier parent -- il ne serait donc pas pousse.
Les ~55 lignes d'infrastructure HTTP ci-dessous (COUNTRY_CODES, session a pool
dimensionne, retry/back-off 429-5xx) sont donc dupliquees depuis
coupa_common.py. Toute correction faite ici doit etre reportee la-bas, et
inversement.

Les CLI de ce dossier (bulk_update_sim.py, cleanup_p2p_duplicates.py) tournent
en local et continuent d'importer coupa_common pour leur plomberie
(environments.xlsx, parallelisme, rapport CSV). Ils passent leur propre session
a ces fonctions : les deux implementations sont interchangeables.
"""

import json
import re
import time
from decimal import Decimal, InvalidOperation

import requests
import urllib3
from concurrent.futures import ThreadPoolExecutor
from requests.adapters import HTTPAdapter

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

TIMEOUT         = 30
MAX_RETRIES     = 4    # tentatives supplementaires sur 429 / 5xx
DEFAULT_WORKERS = 8    # taille par defaut du pool de connexions HTTP
# Repousse asynchrone SIM -> P2P : plutot qu'une attente fixe calee sur le pire
# cas, on relit jusqu'a ce que l'etat P2P soit stable (deux lectures egales).
SETTLE_POLL_DELAY = 1.5  # s entre deux relectures
SETTLE_MAX_READS  = 4    # plafond de relectures
INNER_WORKERS     = 4    # appels independants d'UN fournisseur, en parallele

# ---------------------------------------------------------------------------
# Infrastructure HTTP — copie de coupa_common.py (voir AUTONOMIE VOLONTAIRE)
# ---------------------------------------------------------------------------
COUNTRY_CODES = {
    "FRANCE": "FR", "ALLEMAGNE": "DE", "GERMANY": "DE",
    "ESPAGNE": "ES", "SPAIN": "ES", "ITALIE": "IT", "ITALY": "IT",
    "ROYAUME-UNI": "GB", "UK": "GB", "BELGIQUE": "BE", "BELGIUM": "BE",
    "SUISSE": "CH", "SWITZERLAND": "CH", "PAYS-BAS": "NL", "NETHERLANDS": "NL",
    "PORTUGAL": "PT", "AUTRICHE": "AT", "AUSTRIA": "AT",
    "POLOGNE": "PL", "POLAND": "PL",
    "USA": "US", "ETATS-UNIS": "US", "UNITED STATES": "US",
}

SCOPES_SIM = " ".join([
    "core.supplier_information_sites.read",
    "core.supplier_information_sites.write",
    "core.supplier_information_tax_registrations.delete",
    "core.supplier_information_tax_registrations.read",
    "core.supplier_information_tax_registrations.write",
    "core.supplier.read", "core.supplier.write",
    "core.common.read", "core.common.write",
])

def headers(token, content_type="application/json"):
    h = {"Authorization": f"Bearer {token}", "Accept": content_type}
    if content_type:
        h["Content-Type"] = content_type
    return h

def make_session(workers=DEFAULT_WORKERS):
    """Session HTTP réutilisable avec un pool dimensionné pour la concurrence.

    Sans ce dimensionnement, urllib3 rouvre une connexion TLS par appel dès que
    la concurrence dépasse la taille du pool par défaut (10).
    """
    session = requests.Session()
    # x4 : chaque fournisseur lance en plus quelques appels independants en
    # parallele (INNER_WORKERS). Sans marge, urllib3 jette les connexions
    # excedentaires et on reouvre un handshake TLS a chaque fois.
    taille = max(workers * INNER_WORKERS, 16)
    adapter = HTTPAdapter(pool_connections=taille, pool_maxsize=taille, max_retries=0)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session

def request(session, method, url, token, content_type="application/json", **kwargs):
    """HTTP avec retry / back-off exponentiel sur 429 et 5xx (respecte Retry-After).

    Retourne la réponse (même après échec des retries) ou lève l'exception réseau
    si toutes les tentatives échouent. Indispensable dès qu'on parallélise :
    Coupa rate-limite.
    """
    hdrs = headers(token, content_type)
    delay = 1.0
    resp = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = session.request(method, url, headers=hdrs,
                                   verify=False, timeout=TIMEOUT, **kwargs)
        except requests.RequestException:
            if attempt < MAX_RETRIES:
                time.sleep(delay)
                delay *= 2
                continue
            raise
        # Rate limit ou erreur serveur -> on retente.
        if (resp.status_code == 429 or resp.status_code >= 500) and attempt < MAX_RETRIES:
            retry_after = resp.headers.get("Retry-After", "")
            wait = float(retry_after) if retry_after.isdigit() else delay
            time.sleep(wait)
            delay *= 2
            continue
        return resp
    return resp

SIM_FIELDS = (
    '["id","status","name","supplier_id",'
    '{"custom_fields":["ls_internal_contact"]},'
    '{"supplier_information_addresses":["id","kind","street_address","street_address2",'
    '"city","postal_code","state",{"country":["id","code","name"]},'
    '{"supplier_information_tax_registrations":["id","number","active","local",'
    '{"country":["code"]}]}]}]'
)

# Valeurs de la colonne "Active" qui declenchent la desactivation du P2P.
INACTIVE_VALUES = {"no", "non", "false", "0"}


# ---------------------------------------------------------------------------
# Helpers de lecture des réponses Coupa
# ---------------------------------------------------------------------------

def val(d, *keys):
    """Cherche une cle sous forme underscore OU hyphen : l'API Coupa alterne."""
    for key in keys:
        for k in (key, key.replace("_", "-")):
            if k in d:
                return d[k]
    return None


def as_bool(raw):
    """Normalise un booleen Coupa : l'API renvoie tantot True, tantot 'true'.

    Sans cette normalisation, comparer directement t.get('local') a un booleen
    Python echoue silencieusement quand l'API renvoie une chaine -- le script
    croit alors que la tax reg n'existe pas et la recree, ce qui produit
    exactement les doublons que cleanup_p2p_duplicates.py doit reparer.
    """
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() == "true"


def is_active(t):
    return isinstance(t, dict) and as_bool(t.get("active"))


def as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


_RE_ZEROS_FINAUX = re.compile(r"^-?\d+\.0+$")
_RE_SCIENTIFIQUE = re.compile(r"^-?\d+(?:\.\d+)?[eE][+-]?\d+$")


def as_text(value):
    """Texte d'une cellule, debarrasse des artefacts numeriques de pandas.

    Les numeros fiscaux (SIRET, SIREN, TVA) et les codes postaux sont du
    TEXTE, jamais des nombres. Or pandas bascule une colonne entiere en
    flottant des qu'une seule cellule est vide : le SIRET 708002100012
    devient alors '708002100012.0', valeur envoyee telle quelle a Coupa.
    Excel peut aussi stocker un long numero en notation scientifique.

        '708002100012.0'      -> '708002100012'
        '7.08002100012e+11'   -> '708002100012'
        'nan' / '' / None     -> None
        'FR60352191787'       -> inchange
    """
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in ("nan", "none", "nat", "null"):
        return None
    if _RE_ZEROS_FINAUX.match(s):
        return s.split(".")[0]
    if _RE_SCIENTIFIQUE.match(s):
        try:
            d = Decimal(s)
            if d == d.to_integral_value():
                return format(d.to_integral_value(), "f")
        except (InvalidOperation, ValueError):
            pass
    return s


def country_code(value, default=None):
    """Retourne (code_ISO, erreur).

    Coupa attend un code ISO a 2 lettres ('FR', 'DE'). On accepte aussi les
    quelques libelles courants de COUNTRY_CODES par tolerance.

    - valeur absente        -> (default, None)   rien a mettre a jour
    - 'FR' / 'de'           -> ('FR' / 'DE', None)
    - 'FRANCE'              -> ('FR', None)
    - 'Deutschland', 'XYZ'  -> (None, message)   remonte en erreur, JAMAIS
                                                 remplace silencieusement par
                                                 le defaut : ecrire le mauvais
                                                 pays est pire que ne rien faire
    """
    if value is None or not str(value).strip():
        return default, None
    v = str(value).strip()
    if len(v) == 2 and v.isalpha():
        return v.upper(), None
    code = COUNTRY_CODES.get(v.upper())
    if code:
        return code, None
    return None, (f"pays '{v}' non reconnu : renseigner le code ISO "
                  f"a 2 lettres (FR, DE, IT...)")


# ---------------------------------------------------------------------------
# Contact interne inactif
# ---------------------------------------------------------------------------

# Nom technique du champ personnalise cote Coupa.
CHAMP_CONTACT = "ls-internal-contact"

_RE_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _texte_erreur(r):
    """Message d'erreur exploitable.

    Coupa echappe l'esperluette dans le JSON brut : r.text contient
    "L\\u0026S Internal Contact", pas "L&S Internal Contact". Chercher
    directement dans r.text echoue donc. On redecode le corps avant comparaison.
    """
    try:
        return json.dumps(r.json(), ensure_ascii=False)
    except ValueError:
        return r.text


def _norm(v):
    """Texte comparable : minuscules, sans caractere non alphanumerique."""
    texte = _texte_erreur(v) if hasattr(v, "text") else str(v)
    return _RE_NON_ALNUM.sub("", texte.lower())


def erreur_tva_invalide(v):
    """La reponse denonce-t-elle une TVA invalide sur le fournisseur P2P ?

        "Supplier record associated with this record contains an invalid VAT
         ID. Please correct the VAT ID format for  on the supplier record..."

    Le blanc avant "on the supplier record" est le nom de pays manquant : la
    cause la plus frequente est une tax registration P2P SANS PAYS, que Coupa
    ne sait donc pas valider. Accepte une reponse ou un texte deja extrait.
    """
    return "invalidvatid" in _norm(v)


def erreur_contact_interne(r):
    """La reponse denonce-t-elle un L&S Internal Contact inactif ?

    Coupa refuse TOUTE ecriture sur une fiche dont le contact interne designe un
    utilisateur desactive, meme si l'ecriture ne touche pas ce champ. Le libelle
    varie selon l'endpoint :
        "L&S Internal Contact Value is not active."
        "ls-internal-contact" / "ls_internal_contact"
        "supplier owner ..."
    On normalise (minuscules, suppression de tout caractere non alphanumerique)
    avant de comparer. Sans cela, l'esperluette et les espaces de
    "L&S Internal Contact" ne correspondaient a aucun motif : le rattrapage
    existait mais ne se declenchait jamais sur le message reellement renvoye.
    """
    t = _norm(r)
    return "lsinternalcontact" in t or "supplierowner" in t


# Pays applique aux tax registrations P2P qui n'en ont aucune. Coupa bloque
# toute ecriture sur la fiche SIM tant qu'une tax reg P2P reste sans pays.
PAYS_FORCE_P2P = "FR"


def forcer_pays_p2p(session, base_url, token, p2p_id, code=PAYS_FORCE_P2P,
                    dry_run=False):
    """Pose un pays sur les tax regs P2P ACTIVES qui n'en ont pas.

    Retourne (lignes de log, quelque_chose_a_change).

    On ne touche jamais a une tax reg qui a deja un pays : seules celles sans
    pays bloquent la validation. Le code applique est force (FR par defaut) et
    chaque numero concerne est journalise -- sur une TVA etrangere, par exemple
    suisse, FR serait faux et doit rester visible dans le rapport.
    """
    r = request(session, "GET", f"{base_url}/api/suppliers/{p2p_id}", token)
    if r.status_code != 200:
        return [f"P2P {p2p_id} illisible : HTTP {r.status_code}"], False

    lignes, par_adresse = [], {}
    for a in r.json().get("supplier-addresses", []):
        for t in a.get("tax-registrations", []):
            if not is_active(t) or (t.get("country") or {}).get("code"):
                continue
            par_adresse.setdefault(a["id"], []).append(
                {"id": t["id"], "country": {"code": code}})
            lignes.append(f"P2P tax reg {t['id']} ({t.get('number')}) : "
                          f"pays absent -> {code} force")

    if not par_adresse:
        return [], False
    if dry_run:
        return lignes, True

    for addr_id, trs in par_adresse.items():
        rr = request(session, "PUT", f"{base_url}/api/suppliers/{p2p_id}", token,
                     data=json.dumps({"supplier-addresses": [
                         {"id": addr_id, "tax-registrations": trs}]}))
        if rr.status_code not in (200, 201):
            lignes.append(f"[ECHEC] pays force sur P2P adresse {addr_id} : "
                          f"HTTP {rr.status_code} {rr.text[:120]}")
            return lignes, False
    return lignes, True


def vider_contact_interne(session, base_url, token, sim_id):
    """Vide le champ L&S Internal Contact d'une fiche SIM. Retourne ok."""
    r = request(session, "PUT", f"{base_url}/api/supplier_information/{sim_id}",
                token, data=json.dumps({"custom-fields": {CHAMP_CONTACT: ""}}))
    return r.status_code in (200, 201)


# ---------------------------------------------------------------------------
# Appels API — SIM
# ---------------------------------------------------------------------------

def get_sim_id(session, base_url, token, p2p_id):
    """Retourne (sim_id, sim_name, erreur)."""
    r = request(session, "GET", f"{base_url}/api/supplier_information", token,
                params={"supplier_id": p2p_id,
                        "fields": '["id","supplier_id","status","name"]'})
    if r.status_code != 200:
        return None, None, f"HTTP {r.status_code}"
    results = r.json()
    if not isinstance(results, list) or not results:
        return None, None, "aucun SIM trouve pour ce P2P"
    if len(results) > 1:
        # Plusieurs SIM : prendre le plus recent (id le plus grand).
        results.sort(key=lambda x: x.get("id", 0), reverse=True)
    return results[0]["id"], results[0].get("name", ""), None


def get_sim(session, base_url, token, sim_id):
    return request(session, "GET", f"{base_url}/api/supplier_information/{sim_id}",
                   token, params={"fields": SIM_FIELDS})


def update_sim(session, base_url, token, sim_id, addr_id,
               name, display_name, street, street2, city, postal, cc, dry_run):
    """Maj nom / display name / adresse primaire du SIM. Retourne (ok, detail).

    REGLE : un champ non renseigne n'est PAS envoye, donc pas modifie dans
    Coupa. `street2` fait exception utile : la chaine vide est transmise telle
    quelle, ce qui vide la ligne 2 de l'adresse. On distingue donc
    "colonne non mappee" (None -> on ne touche pas) de "colonne mappee, cellule
    vide" ("" -> on efface).
    """
    if dry_run:
        return True, "simulation"
    payload = {}
    if name:
        payload["name"] = name
    if display_name:
        payload["display-name"] = display_name
    if any(v is not None and v != "" for v in (street, city, postal, cc)) or street2 is not None:
        a = {"id": addr_id}
        if street:            a["street-address"]  = street
        if street2 is not None: a["street-address2"] = street2
        if city:              a["city"]            = city
        if postal:            a["postal-code"]     = postal
        if cc:                a["country"]         = {"code": cc}
        payload["supplier-information-addresses"] = [a]
    if not payload:
        return True, "rien a mettre a jour"

    url = f"{base_url}/api/supplier_information/{sim_id}"
    r = request(session, "PUT", url, token, data=json.dumps(payload))
    if r.status_code in (200, 201):
        return True, f"HTTP {r.status_code}"

    # Contact interne pointant un utilisateur desactive : Coupa bloque toute
    # ecriture. On vide le champ dans la meme requete et on retente une fois.
    if erreur_contact_interne(r):
        payload["custom-fields"] = {CHAMP_CONTACT: ""}
        r2 = request(session, "PUT", url, token, data=json.dumps(payload))
        if r2.status_code in (200, 201):
            return True, f"HTTP {r2.status_code} (contact interne inactif vide)"
        return False, f"HTTP {r2.status_code}: {r2.text[:250]}"
    return False, f"HTTP {r.status_code}: {r.text[:250]}"


def deactivate_sim_tax_reg(session, base_url, token, tr_id, dry_run):
    """Retourne (ok, detail).

    Coupa REVALIDE le numero a chaque ecriture, meme quand on ne touche qu'au
    champ active. Une tax reg mal saisie a l'origine -- typiquement un SIRET
    enregistre en local=false, donc controle comme un numero de TVA -- est donc
    IMPOSSIBLE a desactiver par cette voie : Coupa renvoie 400 "Invalid VAT ID
    format". Ces cas doivent remonter en erreur et non passer inapercus.
    """
    if dry_run:
        return True, "simulation"
    r = request(session, "PUT",
                f"{base_url}/api/supplier_information_tax_registrations/{tr_id}",
                token, data=json.dumps({"id": tr_id, "active": False}))
    if r.status_code in (200, 201):
        return True, f"HTTP {r.status_code}"
    return False, f"HTTP {r.status_code}: {r.text[:200]}"


def create_sim_tax_reg(session, base_url, token, sim_id, addr_id, number,
                       local, cc, dry_run):
    if dry_run:
        return True, "simulation"
    r = request(session, "POST",
                f"{base_url}/api/supplier_information_tax_registrations", token,
                data=json.dumps({
                    "number": number,
                    "supplier-information-address-id": addr_id,
                    "supplier-information-id": sim_id,
                    "active": True, "local": local,
                    "country": {"code": cc},
                }))
    if r.status_code in (200, 201):
        return True, r.json().get("id", "?")

    # Meme blocage possible ici : la creation d'une tax reg est refusee si la
    # fiche SIM porte un contact interne inactif. On vide puis on retente.
    if erreur_contact_interne(r):
        if vider_contact_interne(session, base_url, token, sim_id):
            r2 = request(session, "POST",
                         f"{base_url}/api/supplier_information_tax_registrations",
                         token, data=json.dumps({
                             "number": number,
                             "supplier-information-address-id": addr_id,
                             "supplier-information-id": sim_id,
                             "active": True, "local": local,
                             "country": {"code": cc},
                         }))
            if r2.status_code in (200, 201):
                return True, r2.json().get("id", "?")
            return False, r2.text[:200]
    return False, r.text[:200]


# ---------------------------------------------------------------------------
# Appels API — P2P
# ---------------------------------------------------------------------------

def get_p2p(session, base_url, token, p2p_id):
    return request(session, "GET", f"{base_url}/api/suppliers/{p2p_id}", token)


def deactivate_p2p_tax_reg(session, base_url, token, p2p_id, addr_id, tr_id, dry_run):
    if dry_run:
        return True
    r = request(session, "PUT", f"{base_url}/api/suppliers/{p2p_id}", token,
                data=json.dumps({"supplier-addresses": [
                    {"id": addr_id, "tax-registrations": [{"id": tr_id, "active": False}]}]}))
    return r.status_code in (200, 201)


def create_p2p_tax_reg(session, base_url, token, p2p_id, addr_id, number,
                       local, cc, dry_run):
    if dry_run:
        return True
    r = request(session, "PUT", f"{base_url}/api/suppliers/{p2p_id}", token,
                data=json.dumps({"supplier-addresses": [{
                    "id": addr_id,
                    "tax-registrations": [{"number": number, "active": True,
                                           "local": local,
                                           "country": {"code": cc}}]}]}))
    return r.status_code in (200, 201)


def deactivate_p2p_supplier(session, base_url, token, p2p_id, dry_run):
    """Passe le fournisseur P2P en statut inactive. Retourne (ok, detail)."""
    if dry_run:
        return True, "simulation"
    r = request(session, "PUT", f"{base_url}/api/suppliers/{p2p_id}", token,
                data=json.dumps({"status": "inactive"}))
    if r.status_code in (200, 201):
        return True, f"HTTP {r.status_code}"
    return False, f"HTTP {r.status_code}: {r.text[:250]}"


# ---------------------------------------------------------------------------
# Opérations composées
# ---------------------------------------------------------------------------

def active_tax_reg_keys(p2p_json):
    """Cles (number, local_normalise) des tax regs P2P actives, toutes adresses."""
    keys = set()
    for a in p2p_json.get("supplier-addresses", []):
        for t in a.get("tax-registrations", []):
            if is_active(t):
                keys.add((str(t.get("number")), as_bool(t.get("local"))))
    return keys



def _premiere_adresse(p2p_json):
    addrs = p2p_json.get("supplier-addresses", [])
    return addrs[0].get("id") if addrs else None


def reconcile_p2p_tax_regs(session, base_url, token, p2p_id, addr_id,
                           tax_regs, cc, dry_run):
    """Aligne les tax regs P2P sur l'etat voulu : cree ce qui manque, desactive
    tout le reste. A appeler APRES les ecritures SIM.

    POURQUOI DANS CET ORDRE
    -----------------------
    Coupa repousse le SIM vers le P2P de facon ASYNCHRONE, quelques secondes
    apres une ecriture SIM (mise a jour d'adresse, creation de tax reg). Cette
    repousse peut RECREER cote P2P des valeurs que l'on vient de desactiver.

    L'ancienne sequence -- desactiver le P2P, puis ecrire le SIM -- laissait
    donc la synchronisation ressusciter l'ancien etat derriere le script :
    constate sur le fournisseur 3419, ou trois tax regs desactivees a 23:11:18
    sont reapparues comme NOUVEAUX enregistrements a 23:11:23, en meme temps
    que les valeurs voulues => 5 tax regs actives au lieu de 3.

    On inverse donc : on ecrit d'abord le SIM, on laisse la synchronisation se
    poser, PUIS on reconcilie le P2P en une seule passe. Tout ce qui est actif
    et hors de l'etat voulu est desactive, quelle que soit son origine.

    Une creation P2P (PUT sans id) est un UPSERT cote Coupa : elle reactive
    l'enregistrement de meme (number, local, country) au lieu d'en creer un
    doublon. C'est ce qui rend cette passe idempotente.

    tax_regs : liste de (number, local, libelle) = l'etat voulu.
    """
    lignes, erreurs = [], []
    voulus = {(str(n), as_bool(l)) for n, l, _ in tax_regs if n}

    if dry_run:
        r = get_p2p(session, base_url, token, p2p_id)
        if r.status_code != 200:
            return lignes, [f"P2P relecture: HTTP {r.status_code}"]
        if addr_id is None:
            addr_id = _premiere_adresse(r.json())
        if addr_id is None:
            return lignes, ["P2P: aucune adresse"]
        actifs = active_tax_reg_keys(r.json())
        for number, local, libelle in tax_regs:
            if not number:
                continue
            deja = (str(number), as_bool(local)) in actifs
            lignes.append(f"P2P {libelle}: " + ("deja present" if deja
                          else f"[DRY RUN] creation ({number}, pays {cc})"))
        if r.status_code == 200:
            for t in _p2p_active_trs(r.json()):
                if (str(t.get("number")), as_bool(t.get("local"))) not in voulus:
                    lignes.append(f"P2P [DRY RUN] desactivation de {t.get('number')} "
                                  f"(id={t.get('id')}, hors perimetre)")
        return lignes, erreurs

    # Attendre que la repousse SIM -> P2P se soit posee, sans attente fixe.
    r, actifs = lire_p2p_stable(session, base_url, token, p2p_id)
    if actifs is None:
        return lignes, [f"P2P relecture: HTTP {r.status_code}"]
    if addr_id is None:
        addr_id = _premiere_adresse(r.json())
    if addr_id is None:
        return lignes, ["P2P: aucune adresse"]

    # 1. Creer (ou reactiver) ce qui manque -- appels independants, en parallele.
    a_creer = [(n, l, lib) for n, l, lib in tax_regs
               if n and (str(n), as_bool(l)) not in actifs]
    for n, l, lib in tax_regs:
        if n and (str(n), as_bool(l)) in actifs:
            lignes.append(f"P2P {lib}: deja present")
    if a_creer:
        oks = en_parallele([
            (lambda n=n, l=l: create_p2p_tax_reg(session, base_url, token, p2p_id,
                                                 addr_id, n, l, cc, dry_run))
            for n, l, _ in a_creer])
        for (n, l, lib), ok in zip(a_creer, oks):
            lignes.append(f"P2P {lib}: {'cree' if ok else 'ECHEC'} ({n}, pays {cc})")
            if not ok:
                erreurs.append(f"P2P {lib}")
        # Nos creations changent l'etat : il faut relire avant de faire le menage.
        r = get_p2p(session, base_url, token, p2p_id)
        if r.status_code != 200:
            erreurs.append(f"P2P relecture finale: HTTP {r.status_code}")
            return lignes, erreurs

    # 2. Desactiver tout ce qui est actif et non voulu -- y compris ce que la
    #    synchronisation vient de recreer avec d'anciennes valeurs.
    en_trop = [t for t in _p2p_active_trs(r.json())
               if (str(t.get("number")), as_bool(t.get("local"))) not in voulus]
    if not en_trop:
        lignes.append("P2P: rien a desactiver")
        return lignes, erreurs

    oks = en_parallele([
        (lambda tid=t.get("id"): deactivate_p2p_tax_reg(session, base_url, token,
                                                        p2p_id, addr_id, tid, dry_run))
        for t in en_trop])
    for t, ok in zip(en_trop, oks):
        lignes.append(f"P2P desactive {t.get('number')} (id={t.get('id')})"
                      + ("" if ok else " ECHEC"))
        if not ok:
            erreurs.append(f"P2P desactivation id={t.get('id')}")

    return lignes, erreurs


def en_parallele(taches):
    """Execute des callables sans argument en parallele, resultats DANS L'ORDRE.

    Les appels d'un meme fournisseur (desactiver 3 tax regs, en creer 3) sont
    independants : les enchainer en serie coute ~1 s chacun pour rien.
    """
    if len(taches) <= 1:
        return [t() for t in taches]
    with ThreadPoolExecutor(max_workers=min(INNER_WORKERS, len(taches))) as pool:
        return [f.result() for f in [pool.submit(t) for t in taches]]


def lire_p2p_stable(session, base_url, token, p2p_id):
    """Relit le P2P jusqu'a ce que l'ensemble des tax regs actives soit stable.

    Coupa repousse le SIM vers le P2P quelques secondes apres une ecriture SIM.
    Lire trop tot, c'est rater ce qu'il vient de recreer et laisser des tax regs
    actives en trop. Une attente fixe calee sur le pire cas fait perdre du temps
    a tout le monde ; on relit donc jusqu'a obtenir deux lectures identiques.

    Retourne (reponse, cles_actives) ou (reponse, None) si la lecture echoue.
    """
    precedent, r = None, None
    for essai in range(SETTLE_MAX_READS):
        r = get_p2p(session, base_url, token, p2p_id)
        if r.status_code != 200:
            return r, None
        cles = active_tax_reg_keys(r.json())
        if precedent is not None and cles == precedent:
            return r, cles
        precedent = cles
        if essai < SETTLE_MAX_READS - 1:
            time.sleep(SETTLE_POLL_DELAY)
    return r, precedent


def _p2p_active_trs(p2p_json):
    """Tax regs P2P actives, toutes adresses confondues."""
    return [t for a in p2p_json.get("supplier-addresses", [])
            for t in a.get("tax-registrations", []) if is_active(t)]



def find_p2p_duplicates(p2p_json):
    """Doublons de tax regs actives sur la 1re adresse P2P.

    Retourne (address_id, [(number, local, gardee, [doublons])]).
    La tax reg au plus petit id est conservee : c'est celle creee en premier
    par la sync automatique SIM -> P2P.
    """
    addrs = p2p_json.get("supplier-addresses", [])
    if not addrs:
        return None, []
    addr = addrs[0]
    groupes = {}
    for t in addr.get("tax-registrations", []):
        if is_active(t):
            groupes.setdefault((str(t.get("number")), as_bool(t.get("local"))), []).append(t)

    doublons = []
    for (number, local), entries in groupes.items():
        if len(entries) < 2:
            continue
        tries = sorted(entries, key=lambda x: x.get("id", 0))
        doublons.append((number, local, tries[0], tries[1:]))
    return addr.get("id"), doublons


# ---------------------------------------------------------------------------
# Traitement complet d'un fournisseur
# ---------------------------------------------------------------------------

def process_supplier(session, base_url, token, p2p_id, data, flags, dry_run):
    """Traite un fournisseur de bout en bout.

    data  : {tva, siren, siret, street, street2, city, postal, address_country,
             tax_country, name, display_name, active_raw}
            -- None = colonne non mappee, le champ n'est PAS mis a jour
    flags : {address, tax_reg, name, display_name, status}
            -- quelles familles de champs mettre a jour

    Retourne (ok, detail) avec detail = {sim_id, sim_name, log, errors}.

    Enchainement :
      0. Si flags['status'] et colonne Active = Non/No/False -> desactivation
         du P2P, ON S'ARRETE LA. Inutile de mettre a jour l'adresse ou les tax
         regs d'un fournisseur qu'on desactive : aucun appel supplementaire.
      1. Desactivation des tax regs SIM puis P2P
      2. Maj nom / display name / adresse primaire du SIM
      3. Creation des tax regs SIM (TVA local=false, SIREN/SIRET local=true)
      4. Reconciliation du P2P, APRES les ecritures SIM : creation de ce qui
         manque puis desactivation de tout ce qui est actif et non voulu.
         Coupa repousse le SIM vers le P2P de facon asynchrone : nettoyer
         avant d'ecrire laisserait la synchronisation ressusciter l'ancien
         etat (voir reconcile_p2p_tax_regs).
    """
    log_, erreurs = [], []

    # --- Etape 0 : desactivation du fournisseur, court-circuit ---
    active_raw = data.get("active_raw")
    if (flags.get("status") and active_raw
            and str(active_raw).strip().lower() in INACTIVE_VALUES):
        ok, detail = deactivate_p2p_supplier(session, base_url, token, p2p_id, dry_run)
        log_.append(f"P2P: {'desactive' if ok else 'ECHEC desactivation'} "
                    f"(active={active_raw}) -> aucune autre maj")
        return ok, {"sim_id": "", "sim_name": "", "log": log_,
                    "errors": [] if ok else [f"P2P desactivation: {detail}"]}

    sim_id, sim_name, err = get_sim_id(session, base_url, token, p2p_id)
    if err:
        return False, {"error": f"SIM lookup: {err}"}
    log_.append(f"SIM {sim_id} - {sim_name}")

    r = get_sim(session, base_url, token, sim_id)
    if r.status_code != 200:
        return False, {"error": f"GET SIM: HTTP {r.status_code}"}
    addrs = as_list(val(r.json(), "supplier_information_addresses"))
    if not addrs:
        return False, {"error": "aucune adresse SIM"}
    primary = next((a for a in addrs
                    if str(val(a, "kind") or "").lower() == "primary"), None)
    sim_addr    = primary or addrs[0]
    sim_addr_id = val(sim_addr, "id")
    sim_active  = [t for t in as_list(val(sim_addr, "supplier_information_tax_registrations"))
                   if is_active(t)]

    # Le P2P n'est pas lu ici : reconcile_p2p_tax_regs() le fait lui-meme, plus
    # tard, quand la repousse SIM -> P2P s'est posee. Un GET de plus a ce stade
    # ne servirait qu'a recuperer l'id d'adresse -- ~1,8 s par fournisseur.

    # Deux pays distincts : celui de l'adresse et celui des tax registrations.
    # Ils peuvent differer (etablissement dans un pays, immatriculation fiscale
    # dans un autre). Coupa attend un code ISO a 2 lettres.
    # Une valeur non reconnue est une ERREUR : on ne devine pas.
    addr_cc, err_addr = country_code(data.get("address_country"))
    tax_cc,  err_tax  = country_code(data.get("tax_country"), default="FR")
    if err_addr:
        return False, {"sim_id": sim_id, "sim_name": sim_name,
                       "error": f"address country: {err_addr}"}
    if err_tax:
        return False, {"sim_id": sim_id, "sim_name": sim_name,
                       "error": f"tax country: {err_tax}"}

    # --- Desactivation des tax regs existantes ---
    if flags.get("tax_reg") and sim_active:
        res = en_parallele([
            (lambda tid=val(t, "id"): deactivate_sim_tax_reg(session, base_url,
                                                             token, tid, dry_run))
            for t in sim_active])
        n_ok = sum(1 for ok, _ in res if ok)
        log_.append(f"SIM: {n_ok}/{len(sim_active)} tax registrations desactivees")
        # Un echec de desactivation laisse une tax reg active en trop : il doit
        # etre visible dans le rapport, pas noye dans un compteur.
        for t, (ok, detail) in zip(sim_active, res):
            if not ok:
                msg = (f"SIM desactivation impossible de {val(t, 'number')} "
                       f"(id={val(t, 'id')}, local={val(t, 'local')}) : {detail}")
                log_.append(f"  [ERREUR] {msg}")
                erreurs.append(msg)
    # Le P2P n'est PAS nettoye ici : Coupa y repousse le SIM de facon
    # asynchrone apres nos ecritures et ressusciterait l'ancien etat. Le menage
    # se fait en fin de traitement, via reconcile_p2p_tax_regs().

    # Coupa refuse toute ecriture sur la fiche SIM tant que le fournisseur P2P
    # associe porte une tax reg sans pays. On force le pays UNE SEULE FOIS par
    # fournisseur, puis on rejoue l'ecriture qui avait echoue.
    etat_deblocage = {"tente": False}

    def debloquer_tva():
        if etat_deblocage["tente"]:
            return False
        etat_deblocage["tente"] = True
        lignes, change = forcer_pays_p2p(session, base_url, token, p2p_id,
                                         dry_run=dry_run)
        log_.extend(lignes)
        return change

    # --- Maj adresse / nom ---
    do_addr = flags.get("address") and (
        any([data.get("street"), data.get("city"), data.get("postal"), addr_cc])
        or data.get("street2") is not None)
    name  = data.get("name")         if flags.get("name")         else None
    dname = data.get("display_name") if flags.get("display_name") else None
    if do_addr or name or dname:
        def _maj():
            return update_sim(
                session, base_url, token, sim_id, sim_addr_id, name, dname,
                data.get("street")  if do_addr else None,
                data.get("street2") if do_addr else None,
                data.get("city")    if do_addr else None,
                data.get("postal")  if do_addr else None,
                addr_cc             if do_addr else None, dry_run)

        ok, detail = _maj()
        if not ok and erreur_tva_invalide(detail) and debloquer_tva():
            ok, detail = _maj()
        if not ok:
            return False, {"sim_id": sim_id, "sim_name": sim_name,
                           "error": f"SIM update: {detail}"}
        champs_addr = ", ".join(filter(None, [
            "rue"    if data.get("street")  else None,
            "ligne 2" if data.get("street2") is not None else None,
            "ville"  if data.get("city")    else None,
            "CP"     if data.get("postal")  else None,
            f"pays {addr_cc}" if addr_cc    else None]))
        if "contact interne inactif" in detail:
            # Vider ce champ est une modification de donnee : elle doit
            # apparaitre dans le rapport, pas seulement debloquer l'ecriture.
            log_.append("ATTENTION : L&S Internal Contact pointait un utilisateur "
                        "inactif -> champ vide pour permettre la mise a jour")
        log_.append("SIM mis a jour: " + ", ".join(filter(None, [
            f"adresse ({champs_addr})" if do_addr else None,
            "nom" if name else None,
            "display name" if dname else None])))

    # --- Creation des tax regs SIM puis completion du P2P ---
    tax_regs = [(data.get("tva"),   False, "VAT"),
                (data.get("siren"), True,  "SIREN"),
                (data.get("siret"), True,  "SIRET")]
    if flags.get("tax_reg"):
        a_creer = [(n, l, lib) for n, l, lib in tax_regs if n]

        def _creer(lot):
            return en_parallele([
                (lambda n=n, l=l: create_sim_tax_reg(session, base_url, token,
                                                     sim_id, sim_addr_id, n, l,
                                                     tax_cc, dry_run))
                for n, l, _ in lot])

        res = _creer(a_creer)
        # Meme blocage possible ici : on force le pays puis on rejoue les
        # seules creations qui ont echoue pour cette raison.
        bloques = [i for i, (ok, info) in enumerate(res)
                   if not ok and erreur_tva_invalide(info)]
        if bloques and debloquer_tva():
            rejoue = _creer([a_creer[i] for i in bloques])
            for i, r2 in zip(bloques, rejoue):
                res[i] = r2

        for (n, l, lib), (ok, info) in zip(a_creer, res):
            log_.append(f"SIM {lib}: {'cree' if ok else 'ECHEC'} ({n}, pays {tax_cc})")
            if not ok:
                erreurs.append(f"SIM {lib}: {info}")

        # Reconciliation P2P : cree ce qui manque puis desactive tout le reste,
        # une fois la repousse SIM -> P2P passee.
        lignes, errs = reconcile_p2p_tax_regs(
            session, base_url, token, p2p_id, None, tax_regs, tax_cc, dry_run)
        log_.extend(lignes)
        erreurs.extend(errs)

    return len(erreurs) == 0, {"sim_id": sim_id, "sim_name": sim_name,
                               "log": log_, "errors": erreurs}
