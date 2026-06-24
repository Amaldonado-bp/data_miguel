"""
Bulk update Coupa SIM + P2P (Supplier Information Management)
-------------------------------------------------------------
Entrée : fichier Excel avec P2P ID (col B) — le SIM ID est résolu automatiquement
         via GET /api/supplier_information?supplier_id={p2p_id}

Pour chaque ligne :
  STEP 1 : Désactivation tax regs SIM (adresse Primary)
  STEP 2 : Désactivation tax regs P2P (première adresse)
  STEP 3 : Màj adresse SIM + création 3 tax regs SIM (TVA/SIREN/SIRET)
  STEP 4 : Création tax regs P2P manquantes (sync auto Coupa couvre local=False,
            on crée explicitement ce qui n'a pas été auto-synced)

Règle ls-internal-contact (SIM) :
  - Login ABAQUE_LOGIN (défini dans .env) -> remplacé par NCOUTURE_USER_ID
  - Autre user inactif -> vider le champ
  - User actif -> conserver
"""

import argparse
import requests
import pandas as pd
import json
import sys
import os
import shutil
import tempfile
import urllib3
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# ============================================================
#  CONFIGURATION — variables lues depuis le fichier .env
# ============================================================
BASE_URL      = os.environ.get("COUPA_BASE_URL", "")
CLIENT_ID     = os.environ.get("COUPA_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("COUPA_CLIENT_SECRET", "")

# --- Gardes-fous ---
DRY_RUN        = False  # True = aucune écriture, affichage uniquement
TEST_FIRST_ROW = False  # True = traiter uniquement la 1ère ligne de données
# ============================================================

SCOPES = " ".join([
    "core.supplier_information_sites.read",
    "core.supplier_information_sites.write",
    "core.supplier_information_tax_registrations.delete",
    "core.supplier_information_tax_registrations.read",
    "core.supplier_information_tax_registrations.write",
    "core.supplier.read",
    "core.supplier.write",
    "core.common.read",
    "core.common.write",
])

COUNTRY_CODES = {
    "FRANCE": "FR", "ALLEMAGNE": "DE", "GERMANY": "DE",
    "ESPAGNE": "ES", "SPAIN": "ES",
    "ITALIE": "IT", "ITALY": "IT",
    "ROYAUME-UNI": "GB", "UK": "GB",
    "BELGIQUE": "BE", "BELGIUM": "BE",
    "SUISSE": "CH", "SWITZERLAND": "CH",
    "PAYS-BAS": "NL", "NETHERLANDS": "NL",
    "PORTUGAL": "PT", "AUTRICHE": "AT", "AUSTRIA": "AT",
    "POLOGNE": "PL", "POLAND": "PL",
    "USA": "US", "ETATS-UNIS": "US", "UNITED STATES": "US",
}

SIM_FIELDS = (
    '["id","status","name","supplier_id",'
    '{"custom_fields":["ls_internal_contact"]},'
    '{"supplier_information_addresses":["id","kind","street_address","street_address2",'
    '"city","postal_code","state",{"country":["id","code","name"]},'
    '{"supplier_information_tax_registrations":["id","number","active","local",'
    '{"country":["code"]}]}]}]'
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _val(d, *keys):
    """Cherche une clé sous forme underscore OU hyphen dans un dict."""
    for key in keys:
        for k in (key, key.replace("_", "-")):
            if k in d:
                return d[k]
    return None


def _str(v):
    if v is None:
        return ""
    return str(v).strip()


def _is_active(tr):
    raw = tr.get("active") if isinstance(tr, dict) else None
    return raw is True or str(raw).lower() == "true"


# ---------------------------------------------------------------------------
# Authentification
# ---------------------------------------------------------------------------

def get_token():
    url = f"{BASE_URL}/oauth2/token"
    resp = requests.post(url, data={
        "client_id":     CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "grant_type":    "client_credentials",
        "scope":         SCOPES,
    }, verify=False)
    if resp.status_code != 200:
        print(f"[ERREUR] Impossible d'obtenir le token : HTTP {resp.status_code}")
        print(resp.text[:400])
        sys.exit(1)
    token = resp.json().get("access_token")
    print("Token OAuth2 obtenu.\n")
    return token


def _headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept":        "application/json",
        "Content-Type":  "application/json",
    }



# ---------------------------------------------------------------------------
# Appels API
# ---------------------------------------------------------------------------

def get_sim_id_from_p2p(token, p2p_id):
    """Retourne le SIM ID correspondant au P2P supplier ID, ou None si introuvable."""
    url = f"{BASE_URL}/api/supplier_information"
    resp = requests.get(url,
        params={"supplier_id": p2p_id, "fields": '["id","supplier_id","status","name"]'},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        verify=False)
    if resp.status_code != 200:
        print(f"    [ERREUR] Lookup SIM pour P2P {p2p_id} : HTTP {resp.status_code}")
        return None
    results = resp.json()
    if not isinstance(results, list) or not results:
        print(f"    [ERREUR] Aucun SIM trouve pour P2P {p2p_id}")
        return None
    if len(results) > 1:
        # Plusieurs SIM : prendre le plus récent (id le plus grand)
        results.sort(key=lambda x: x.get("id", 0), reverse=True)
        print(f"    [AVERTISSEMENT] {len(results)} SIM trouves pour P2P {p2p_id} -> utilisation du plus recent id={results[0]['id']}")
    sim = results[0]
    print(f"    SIM trouve : id={sim['id']}, name={sim.get('name')}, status={sim.get('status')}")
    return sim["id"]


def get_sim(token, sim_id):
    url = f"{BASE_URL}/api/supplier_information/{sim_id}"
    resp = requests.get(
        url,
        params={"fields": SIM_FIELDS},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        verify=False,
    )
    return resp


def update_address(token, sim_id, address_id, street, city, postal_code,
                   country_code, dry_run):
    url = f"{BASE_URL}/api/supplier_information/{sim_id}"
    payload = {
        "supplier-information-addresses": [{
            "id":               address_id,
            "street-address":   street,
            "street-address2":  "",
            "city":             city,
            "postal-code":      postal_code,
            "country":          {"code": country_code},
        }],
    }
    if dry_run:
        print(f"    [DRY RUN] PUT {url}")
        print(f"             street={street} | city={city} | CP={postal_code} | country={country_code}")
        return True
    resp = requests.put(url, data=json.dumps(payload),
                        headers=_headers(token), verify=False)
    if resp.status_code in (200, 201):
        print(f"    Adresse mise à jour (HTTP {resp.status_code})")
        return True
    err = resp.text.lower()
    if "owner" in err or "ls-internal-contact" in err or "ls_internal_contact" in err:
        print(f"    Erreur supplier owner -> vidage du champ et nouvelle tentative...")
        payload["custom-fields"] = {"ls-internal-contact": ""}
        resp2 = requests.put(url, data=json.dumps(payload),
                             headers=_headers(token), verify=False)
        if resp2.status_code in (200, 201):
            print(f"    Adresse mise à jour après vidage owner (HTTP {resp2.status_code})")
            return True
        print(f"    [ERREUR] Mise à jour adresse (2ème tentative) : HTTP {resp2.status_code}")
        print(f"             {resp2.text[:400]}")
        return False
    print(f"    [ERREUR] Mise à jour adresse : HTTP {resp.status_code}")
    print(f"             {resp.text[:400]}")
    return False


def deactivate_tax_reg(token, tr_id, number, dry_run):
    url = f"{BASE_URL}/api/supplier_information_tax_registrations/{tr_id}"
    payload = {"id": tr_id, "active": False}
    if dry_run:
        print(f"    [DRY RUN] PUT {url}  -> active=false  (number={number})")
        return True
    resp = requests.put(url, data=json.dumps(payload),
                        headers=_headers(token), verify=False)
    if resp.status_code in (200, 201):
        print(f"    Tax reg {tr_id} (number={number}) désactivée (HTTP {resp.status_code})")
        return True
    print(f"    [ERREUR] Désactivation tax reg {tr_id} : HTTP {resp.status_code}")
    print(f"             {resp.text[:300]}")
    return False


def create_tax_reg(token, sim_id, address_id, number, country_code, local, dry_run):
    url = f"{BASE_URL}/api/supplier_information_tax_registrations"
    payload = {
        "number":                            number,
        "supplier-information-address-id":   address_id,
        "supplier-information-id":           sim_id,
        "active":                            True,
        "local":                             local,
        "country":                           {"code": country_code},
    }
    if dry_run:
        print(f"    [DRY RUN] POST {url}")
        print(f"             number={number} | local={local} | country={country_code}")
        return True
    resp = requests.post(url, data=json.dumps(payload),
                         headers=_headers(token), verify=False)
    if resp.status_code in (200, 201):
        new_id = resp.json().get("id", "?")
        print(f"    Tax reg créée  number={number} local={local} (HTTP {resp.status_code}, id={new_id})")
        return True
    print(f"    [ERREUR] Création tax reg number={number} : HTTP {resp.status_code}")
    print(f"             {resp.text[:400]}")
    return False


# ---------------------------------------------------------------------------
# Appels API — P2P
# ---------------------------------------------------------------------------

def get_p2p_supplier(token, p2p_id):
    url = f"{BASE_URL}/api/suppliers/{p2p_id}"
    return requests.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                        verify=False)


def deactivate_p2p_tax_reg(token, p2p_id, address_id, tr_id, number, dry_run):
    url = f"{BASE_URL}/api/suppliers/{p2p_id}"
    payload = {
        "supplier-addresses": [{
            "id": address_id,
            "tax-registrations": [{"id": tr_id, "active": False}],
        }]
    }
    if dry_run:
        print(f"    [DRY RUN] PUT {url}  -> active=false  (P2P tax reg id={tr_id}, number={number})")
        return True
    resp = requests.put(url, data=json.dumps(payload), headers=_headers(token), verify=False)
    if resp.status_code in (200, 201):
        print(f"    P2P tax reg {tr_id} (number={number}) désactivée (HTTP {resp.status_code})")
        return True
    print(f"    [ERREUR] P2P désactivation tax reg {tr_id} : HTTP {resp.status_code}")
    print(f"             {resp.text[:300]}")
    return False


def create_p2p_tax_reg(token, p2p_id, address_id, number, country_code, local, dry_run):
    url = f"{BASE_URL}/api/suppliers/{p2p_id}"
    payload = {
        "supplier-addresses": [{
            "id": address_id,
            "tax-registrations": [{
                "number":  number,
                "active":  True,
                "local":   local,
                "country": {"code": country_code},
            }],
        }]
    }
    if dry_run:
        print(f"    [DRY RUN] PUT {url}  (P2P create tax reg number={number}, local={local})")
        return True
    resp = requests.put(url, data=json.dumps(payload), headers=_headers(token), verify=False)
    if resp.status_code in (200, 201):
        # Retrouver l'id de la tax reg fraichement créée
        addrs = resp.json().get("supplier-addresses", [])
        new_id = "?"
        for a in addrs:
            if a.get("id") == address_id:
                matching = [t for t in a.get("tax-registrations", [])
                            if t.get("number") == number and t.get("active")]
                if matching:
                    new_id = matching[-1].get("id", "?")
        print(f"    P2P tax reg créée  number={number} local={local} (HTTP {resp.status_code}, id={new_id})")
        return True
    print(f"    [ERREUR] P2P création tax reg number={number} : HTTP {resp.status_code}")
    print(f"             {resp.text[:400]}")
    return False


# ---------------------------------------------------------------------------
# Traitement d'un fournisseur
# ---------------------------------------------------------------------------

def process_row(token, p2p_id, siren, siret, tva, street, city, postal, country_name, dry_run):
    sep = "=" * 65
    print(f"\n{sep}")
    print(f"P2P ID : {p2p_id}  |  DRY_RUN={dry_run}")
    print(f"  Adresse  : {street}, {postal} {city}, {country_name}")
    print(f"  TVA={tva}  SIREN={siren}  SIRET={siret}")

    country_code = COUNTRY_CODES.get(country_name.upper().strip())
    if not country_code:
        print(f"  [AVERTISSEMENT] Pays '{country_name}' non trouve -> utilisation de 'FR'")
        country_code = "FR"

    # ------------------------------------------------------------------
    # STEP 0 : Résolution SIM ID + récupération SIM & P2P
    # ------------------------------------------------------------------
    print("\n  [STEP 0] Recuperation SIM et P2P...")
    print(f"  Recherche SIM pour P2P {p2p_id}...")
    sim_id = get_sim_id_from_p2p(token, p2p_id)
    if not sim_id:
        return False

    resp_sim = get_sim(token, sim_id)
    if resp_sim.status_code != 200:
        print(f"  [ERREUR] GET SIM {sim_id} : HTTP {resp_sim.status_code}")
        print(f"           {resp_sim.text[:400]}")
        return False
    sim_data = resp_sim.json()

    addresses = _val(sim_data, "supplier_information_addresses") or []
    if not isinstance(addresses, list):
        addresses = [addresses]
    if not addresses:
        print(f"  [ERREUR] Aucune adresse SIM trouvee pour {sim_id}")
        return False
    primary_addr = next(
        (a for a in addresses if str(_val(a, "kind") or "").lower() == "primary"), None
    )
    sim_addr    = primary_addr or addresses[0]
    sim_addr_id = _val(sim_addr, "id")
    print(f"  SIM adresse : id={sim_addr_id}, kind={_val(sim_addr, 'kind')}")

    tax_regs_raw = _val(sim_addr, "supplier_information_tax_registrations") or []
    if not isinstance(tax_regs_raw, list):
        tax_regs_raw = [tax_regs_raw]
    sim_active_trs = [t for t in tax_regs_raw if _is_active(t)]
    print(f"  SIM tax regs actives : {len(sim_active_trs)}")
    for t in sim_active_trs:
        print(f"    -> id={_val(t,'id')}, number={_val(t,'number')}, local={_val(t,'local')}")

    resp_p2p = get_p2p_supplier(token, p2p_id)
    if resp_p2p.status_code != 200:
        print(f"  [ERREUR] GET P2P {p2p_id} : HTTP {resp_p2p.status_code} {resp_p2p.text[:200]}")
        return False
    p2p_addrs = resp_p2p.json().get("supplier-addresses", [])
    if not p2p_addrs:
        print(f"  [ERREUR] Aucune adresse P2P trouvee pour {p2p_id}")
        return False
    p2p_addr    = p2p_addrs[0]
    p2p_addr_id = p2p_addr.get("id")
    p2p_active_trs = [t for t in p2p_addr.get("tax-registrations", []) if _is_active(t)]
    print(f"  P2P adresse : id={p2p_addr_id}")
    print(f"  P2P tax regs actives : {len(p2p_active_trs)}")
    for t in p2p_active_trs:
        print(f"    -> id={t.get('id')}, number={t.get('number')}, local={t.get('local')}")

    # ------------------------------------------------------------------
    # STEP 1 : Désactivation tax regs SIM
    # ------------------------------------------------------------------
    print(f"\n  [STEP 1] Desactivation {len(sim_active_trs)} tax reg(s) SIM...")
    if not sim_active_trs:
        print("    (aucune)")
    for tr in sim_active_trs:
        deactivate_tax_reg(token, _val(tr, "id"), _val(tr, "number"), dry_run)

    # ------------------------------------------------------------------
    # STEP 2 : Désactivation tax regs P2P
    # ------------------------------------------------------------------
    print(f"\n  [STEP 2] Desactivation {len(p2p_active_trs)} tax reg(s) P2P...")
    if not p2p_active_trs:
        print("    (aucune)")
    for tr in p2p_active_trs:
        deactivate_p2p_tax_reg(token, p2p_id, p2p_addr_id, tr.get("id"), tr.get("number"), dry_run)

    # ------------------------------------------------------------------
    # STEP 3 : Màj adresse SIM + création tax regs SIM
    # ------------------------------------------------------------------
    print("\n  [STEP 3] Maj adresse SIM + creation tax regs SIM...")
    ok = update_address(token, sim_id, sim_addr_id, street, city, postal,
                        country_code, dry_run)
    if not ok:
        print("  [ERREUR] Abandon sur la mise a jour de l'adresse SIM.")
        return False
    create_tax_reg(token, sim_id, sim_addr_id, tva,   "FR", False, dry_run)
    create_tax_reg(token, sim_id, sim_addr_id, siren, "FR", True,  dry_run)
    create_tax_reg(token, sim_id, sim_addr_id, siret, "FR", True,  dry_run)

    # ------------------------------------------------------------------
    # STEP 4 : Création tax regs P2P (uniquement celles manquantes)
    # La sync auto SIM->P2P ne couvre que local=False (TVA).
    # SIREN et SIRET (local=True) doivent être créés explicitement.
    # On vérifie ce qui existe déjà (auto-synced) avant de créer.
    # ------------------------------------------------------------------
    print("\n  [STEP 4] Creation tax regs P2P (manquantes uniquement)...")

    # Re-fetch P2P pour voir ce que la sync auto a déjà créé
    resp_p2p_after = get_p2p_supplier(token, p2p_id)
    if resp_p2p_after.status_code == 200:
        p2p_addrs_after = resp_p2p_after.json().get("supplier-addresses", [])
        p2p_addr_after  = p2p_addrs_after[0] if p2p_addrs_after else {}
        existing_active = {
            (t.get("number"), t.get("local"))
            for t in p2p_addr_after.get("tax-registrations", [])
            if _is_active(t)
        }
    else:
        existing_active = set()

    for number, local in [(tva, False), (siren, True), (siret, True)]:
        if (number, local) in existing_active:
            print(f"    Deja present (auto-sync): number={number}, local={local} -> ignore")
        else:
            create_p2p_tax_reg(token, p2p_id, p2p_addr_id, number, "FR", local, dry_run)

    print(f"\n  P2P {p2p_id} / SIM {sim_id} : traitement termine {'(simulation)' if dry_run else '(reel)'}.")
    return True



# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Bulk update Coupa SIM + P2P")
    parser.add_argument("--file", required=True,
                        help="Chemin vers le fichier Excel d'entrée (ex: Test_suppliers.xlsx)")
    parser.add_argument("--dry-run", action="store_true", default=DRY_RUN,
                        help="Simulation sans écriture (défaut: DRY_RUN constant)")
    parser.add_argument("--test-first-row", action="store_true", default=TEST_FIRST_ROW,
                        help="Traiter uniquement la 1ère ligne de données")
    args = parser.parse_args()

    dry_run       = args.dry_run
    test_first_row = args.test_first_row

    print(f"{'='*65}")
    print(f"  Bulk Update SIM — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"  DRY_RUN={dry_run}  |  TEST_FIRST_ROW={test_first_row}")
    print(f"  Cible : {BASE_URL}")
    print(f"{'='*65}\n")

    input_path = args.file
    print(f"Lecture de '{input_path}'...")

    try:
        df = pd.read_excel(input_path)
    except PermissionError:
        tmp = os.path.join(tempfile.gettempdir(), "sim_input_tmp.xlsx")
        shutil.copy2(input_path, tmp)
        df = pd.read_excel(tmp)

    df = df.where(pd.notnull(df), None)

    if test_first_row:
        df = df.iloc[:1]
        print("MODE TEST activé : 1ère ligne uniquement.\n")

    print(f"{len(df)} ligne(s) à traiter.")

    token = get_token()

    ok_count  = 0
    err_count = 0

    for _, row in df.iterrows():
        p2p_id  = _str(row.iloc[1])   # Col B — P2P ID (obligatoire)
        siren   = _str(row.iloc[5])   # Col F
        siret   = _str(row.iloc[6])   # Col G
        tva     = _str(row.iloc[7])   # Col H
        street  = _str(row.iloc[8])   # Col I
        city    = _str(row.iloc[9])   # Col J
        postal  = _str(row.iloc[10])  # Col K
        country = _str(row.iloc[11])  # Col L

        if not p2p_id or p2p_id.lower() in ("none", "nan", ""):
            print("Ligne ignoree : P2P ID manquant.")
            continue

        success = process_row(token, p2p_id, siren, siret, tva,
                              street, city, postal, country, dry_run)
        if success:
            ok_count += 1
        else:
            err_count += 1

    print(f"\n{'='*65}")
    print(f"Terminé.  OK={ok_count}  ERREURS={err_count}")
    if dry_run:
        print("Rappel : DRY_RUN=True — aucune modification n'a été effectuée.")
    print(f"{'='*65}")


if __name__ == "__main__":
    main()
