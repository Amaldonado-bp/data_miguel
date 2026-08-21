"""
Bulk update Coupa SIM + P2P
============================
Entrée : Excel / CSV avec une colonne de P2P ID — le SIM est résolu
automatiquement via GET /api/supplier_information?supplier_id={p2p_id}.

Colonnes reconnues (noms détectés souplement, toutes optionnelles sauf le P2P ID) :
    p2p id, name, display name, siren, siret, tva/vat,
    adresse/street, address line 2, ville/city, code postal, active
    address country   pays de l'adresse SIM        (aussi : pays / country)
    tax country       pays des tax registrations   (FR par défaut si absente)

Les deux colonnes de pays attendent un CODE ISO à 2 lettres (FR, DE, IT).
Une valeur non reconnue met le fournisseur en erreur au lieu d'écrire un pays
approximatif.

Une colonne non mappée n'est jamais mise à jour. Seule "address line 2" fait
exception : mappée avec une cellule vide, elle efface la ligne 2 de l'adresse.

Pour chaque fournisseur :
    0. Si la colonne Active vaut Non/No/False : passage du P2P en inactive
       et ON PASSE AU SUIVANT — aucune autre mise à jour n'est faite
    1. Désactivation des tax regs SIM existantes (le P2P est traité en 4)
    2. Mise à jour nom / display name / adresse primaire du SIM
       (pays = colonne "address country")
    3. Création des tax regs SIM : TVA (local=false), SIREN et SIRET (local=true)
       (pays = colonne "tax country")
    4. Réconciliation du P2P, APRÈS les écritures SIM : création de ce qui
       manque, puis désactivation de tout ce qui est actif et hors périmètre

Coupa ne propage SIM -> P2P que les tax regs local=false (la TVA), et le fait
de façon ASYNCHRONE. Nettoyer le P2P avant d'écrire le SIM laissait donc la
synchronisation ressusciter l'ancien état juste après. D'où la réconciliation
en fin de traitement, qui rend le résultat indépendant de ce que Coupa a
repoussé entre-temps.

La logique métier vit dans sim_p2p_core.py, partagée avec app.py.

CREDENTIALS : environments.xlsx, garde-fou --env TEST par défaut.
GARDE-FOU   : sans --execute, DRY RUN — aucune écriture.

Exemples
--------
    python bulk_update_sim.py --list-envs
    python bulk_update_sim.py                          TEST, dry run
    python bulk_update_sim.py --execute                TEST, reel
    python bulk_update_sim.py --env PROD --execute     PROD, REEL
    python bulk_update_sim.py --limit 1 --execute      1 fournisseur
    python bulk_update_sim.py --no-tax-reg --execute   adresse/nom seulement
    python bulk_update_sim.py --no-status --execute    ignorer la colonne Active
"""

import argparse
import os
import sys
from collections import Counter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))

from coupa_common import (                                        # noqa: E402
    SCOPES_SIM, add_standard_args, clean_id, get_token, load_dataframe, log,
    make_session, norm_header, print_header, print_summary, resolve_env,
    run_parallel, write_report,
)
from sim_p2p_core import as_text, process_supplier                # noqa: E402

# Motifs de detection des colonnes du fichier d'entree.
COLS = {
    "p2p_id":       [r'p2p.*id', r'coupa.*id', r'supplier.*id', r'^p2p$', r'^id$'],
    "name":         [r'^name$', r'^nom$', r'raison.{0,5}sociale'],
    "display_name": [r'display.{0,5}name', r'nom.{0,5}affich'],
    # "address line 2" doit passer AVANT "street" : sinon le motif adresse\b
    # revendique la colonne ligne 2 (l'attribution est exclusive).
    "street2":      [r'address.*line.*2', r'street.*(line.*)?2',
                     r'adresse.*(ligne.*)?2', r'complement.*adresse'],
    "street":       [r'adresse.{0,5}(n|rue|1)', r'^rue$', r'^street', r'adresse\b'],
    "city":         [r'^ville$', r'^city$'],
    "postal":       [r'code.{0,5}postal', r'postal.{0,5}code', r'\bcp\b', r'zip'],
    # Deux pays distincts. Les motifs "address country" / "tax country" passent
    # en premier ; ^pays$ / ^country$ restent acceptes pour l'adresse afin que
    # les anciens fichiers continuent de fonctionner.
    "address_country": [r'address.*country', r'pays.*adresse', r'adresse.*pays',
                        r'^pays$', r'^country$'],
    "tax_country":     [r'tax.*country', r'pays.*(tva|fiscal|taxe)',
                        r'(tva|fiscal|taxe).*pays'],
    "tva":          [r'\btva\b', r'\bvat\b'],
    "siren":        [r'\bsiren\b'],
    "siret":        [r'\bsiret\b'],
    "active_raw":   [r'\bactive\b', r'\bactif\b'],
}


def map_columns(df):
    """{champ: nom de colonne}. Les champs introuvables valent None.

    Attribution EXCLUSIVE : une colonne deja prise par un champ ne peut plus
    etre revendiquee par un autre. Sans cela une colonne "PAYS TVA" serait a la
    fois le pays des tax regs et le numero de TVA.
    """
    import re
    mapping, pris = {}, set()
    for champ, motifs in COLS.items():
        trouve = None
        for motif in motifs:
            for col in df.columns:
                if col not in pris and re.search(motif, norm_header(col)):
                    trouve = col
                    break
            if trouve:
                break
        if trouve:
            pris.add(trouve)
        mapping[champ] = trouve
    return mapping


def read_rows(path, forced_id_col=None):
    """Retourne {p2p_id: data} en conservant l'ordre du fichier."""
    df = load_dataframe(path)
    mapping = map_columns(df)
    if forced_id_col:
        mapping["p2p_id"] = forced_id_col
    if not mapping["p2p_id"]:
        sys.exit("[ERREUR] Colonne P2P ID introuvable.\n"
                 f"         Colonnes disponibles : {list(df.columns)}\n"
                 "         Relancer avec --column \"<nom>\".")

    trouvees = {k: v for k, v in mapping.items() if v}
    print("Colonnes detectees : " + ", ".join(f"{k}='{v}'" for k, v in trouvees.items()))
    absentes = [k for k, v in mapping.items() if not v]
    if absentes:
        print(f"Colonnes absentes (ignorees) : {', '.join(absentes)}")

    def cell(row, champ):
        col = mapping.get(champ)
        if not col:
            return None                       # colonne non mappee -> non modifie
        # as_text() retire les artefacts numeriques de pandas : un SIRET lu
        # dans une colonne devenue flottante vaudrait "708002100012.0".
        texte = as_text(row.get(col)) or ""
        if champ == "street2":
            # Seul champ ou une cellule vide est un ordre : effacer la ligne 2.
            return texte
        return texte or None

    lignes, vides, doublons = {}, 0, 0
    for row in df.to_dict("records"):
        p2p_id = clean_id(row.get(mapping["p2p_id"]))
        if not p2p_id:
            vides += 1
            continue
        if p2p_id in lignes:
            doublons += 1
            continue
        lignes[p2p_id] = {champ: cell(row, champ) for champ in COLS if champ != "p2p_id"}

    if vides:
        print(f"{vides} ligne(s) ignoree(s) : P2P ID vide.")
    if doublons:
        print(f"{doublons} doublon(s) ignore(s).")
    return lignes


def traiter(session, base_url, token, p2p_id, data, flags, dry_run):
    """Adapte process_supplier au format de ligne de rapport, log atomique."""
    try:
        ok, detail = process_supplier(session, base_url, token, p2p_id,
                                      data, flags, dry_run)
    except Exception as exc:
        log(f"  {p2p_id} : [ERREUR] exception {exc}")
        return {"p2p_id": p2p_id, "sim_id": "", "nom": "",
                "resultat": "erreur", "detail": f"exception: {exc}"}

    msg = [f"  {p2p_id} | {detail.get('sim_name', '')}"]
    msg += [f"    {l}" for l in detail.get("log", [])]
    for e in detail.get("errors", []):
        msg.append(f"    [ERREUR] {e}")
    if "error" in detail:
        msg.append(f"    [ERREUR] {detail['error']}")
    log("\n".join(msg))

    return {"p2p_id":   p2p_id,
            "sim_id":   detail.get("sim_id", ""),
            "nom":      detail.get("sim_name", ""),
            "resultat": "ok" if ok else "erreur",
            "detail":   (" / ".join(detail.get("log", [])) if ok
                         else detail.get("error") or "; ".join(detail.get("errors", [])))}


def main():
    parser = argparse.ArgumentParser(description="Bulk update Coupa SIM + P2P")
    add_standard_args(parser)
    parser.add_argument("--no-address",  action="store_true", help="Ne pas toucher a l'adresse.")
    parser.add_argument("--no-tax-reg",  action="store_true", help="Ne pas toucher aux tax regs.")
    parser.add_argument("--no-name",     action="store_true", help="Ne pas toucher au nom.")
    parser.add_argument("--no-status",   action="store_true",
                        help="Ne pas desactiver les fournisseurs (ignore la colonne Active).")
    args = parser.parse_args()

    dry_run = not args.execute
    workers = max(1, args.workers)
    flags = {"address": not args.no_address, "tax_reg": not args.no_tax_reg,
             "name": not args.no_name, "display_name": not args.no_name,
             "status": not args.no_status}

    cfg = resolve_env(args, SCRIPT_DIR)
    actives = [k for k, v in flags.items() if v] or ["(aucune)"]
    print_header("Bulk update SIM + P2P", cfg["env_label"], cfg["base_url"],
                 dry_run, workers, extra=[f"Mises a jour  : {', '.join(actives)}"])

    print(f"Lecture de '{cfg['input_file']}'")
    print(f"  (origine : {cfg['file_origin']})")
    lignes = read_rows(cfg["input_file"], args.column)
    if not lignes:
        sys.exit("[ERREUR] Aucun fournisseur exploitable.")

    ids = list(lignes)
    if args.limit:
        ids = ids[:args.limit]
        print(f"MODE TEST : {len(ids)} premier(s) fournisseur(s).")
    print(f"{len(ids)} fournisseur(s) a traiter.\n")

    token   = get_token(cfg["base_url"], cfg["client_id"], cfg["client_secret"],
                        scopes=SCOPES_SIM)
    session = make_session(workers)

    results = run_parallel(
        ids,
        lambda i: traiter(session, cfg["base_url"], token, i, lignes[i], flags, dry_run),
        workers=workers)

    counts = Counter(r["resultat"] for r in results)
    print_summary({"OK": counts.get("ok", 0), "Erreurs": counts.get("erreur", 0)}, dry_run)
    write_report(results, SCRIPT_DIR, "bulk_update_sim", dry_run, args.output)

    if counts.get("erreur"):
        sys.exit(1)


if __name__ == "__main__":
    main()
