"""
Nettoyage des doublons de tax registrations P2P
================================================
Coupa propage SIM -> P2P les tax registrations local=false (la TVA). Une
ancienne version de bulk_update_sim.py creait EN PLUS les tax regs P2P a la
main, sans relire au prealable => tax regs en double par fournisseur.

Ce script detecte les doublons (meme number + meme local) sur l'adresse P2P et
desactive celui au plus grand id — le cree manuellement, donc le plus recent.
La tax reg conservee est celle au plus petit id : celle de la sync automatique.

QUAND L'UTILISER
  bulk_update_sim.py reconcilie desormais le P2P APRES ses ecritures SIM
  (reconcile_p2p_tax_regs dans sim_p2p_core.py) : il desactive lui-meme tout
  ce qui est actif et hors perimetre, y compris ce que la synchronisation
  Coupa a pu recreer. Il ne produit donc plus de doublons. Ce script reste
  utile pour :
    - remettre a plat les fournisseurs traites par l'ancienne version
    - controler ponctuellement qu'aucun doublon n'est reapparu

CREDENTIALS : environments.xlsx, garde-fou --env TEST par defaut.
GARDE-FOU   : sans --execute, DRY RUN — aucune ecriture.

Exemples
--------
    python cleanup_p2p_duplicates.py --list-envs
    python cleanup_p2p_duplicates.py                       TEST, dry run
    python cleanup_p2p_duplicates.py --env PROD            PROD, dry run
    python cleanup_p2p_duplicates.py --env PROD --execute  PROD, REEL
"""

import argparse
import os
import sys
from collections import Counter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))

from coupa_common import (                                        # noqa: E402
    SCOPES_SUPPLIER, add_standard_args, get_token, log, make_session,
    print_header, print_summary, read_ids, resolve_env, run_parallel,
    write_report,
)
from sim_p2p_core import (                                        # noqa: E402
    deactivate_p2p_tax_reg, find_p2p_duplicates, get_p2p,
)


def process_supplier(session, base_url, token, p2p_id, dry_run):
    """Cherche et desactive les doublons d'un fournisseur. Une ligne de rapport."""
    try:
        r = get_p2p(session, base_url, token, p2p_id)
    except Exception as exc:
        log(f"  [ERREUR] GET P2P {p2p_id} : exception {exc}")
        return {"p2p_id": p2p_id, "doublons": 0, "desactives": 0,
                "resultat": "erreur", "detail": f"exception: {exc}"}

    if r.status_code != 200:
        log(f"  [ERREUR] GET P2P {p2p_id} : HTTP {r.status_code}")
        return {"p2p_id": p2p_id, "doublons": 0, "desactives": 0,
                "resultat": "erreur", "detail": f"HTTP {r.status_code}"}

    address_id, doublons = find_p2p_duplicates(r.json())
    if address_id is None:
        log(f"  {p2p_id} : aucune adresse P2P")
        return {"p2p_id": p2p_id, "doublons": 0, "desactives": 0,
                "resultat": "sans_adresse", "detail": "aucune adresse P2P"}

    if not doublons:
        log(f"  {p2p_id} : aucun doublon")
        return {"p2p_id": p2p_id, "doublons": 0, "desactives": 0,
                "resultat": "rien_a_faire", "detail": "aucun doublon"}

    msg = [f"  {p2p_id} | adresse {address_id}"]
    n_dup = n_ok = 0
    echecs = []
    for number, local, gardee, dups in doublons:
        msg.append(f"    Doublon number={number} local={local} "
                   f"-> conserve id={gardee.get('id')}")
        for d in dups:
            n_dup += 1
            if dry_run:
                msg.append(f"      [DRY RUN] desactivation id={d.get('id')}")
                n_ok += 1
                continue
            ok = deactivate_p2p_tax_reg(session, base_url, token, p2p_id,
                                        address_id, d.get("id"), dry_run)
            msg.append(f"      {'Desactive' if ok else '[ERREUR] echec'} id={d.get('id')}")
            if ok:
                n_ok += 1
            else:
                echecs.append(str(d.get("id")))
    log("\n".join(msg))

    return {"p2p_id": p2p_id, "doublons": n_dup, "desactives": n_ok,
            "resultat": "erreur" if echecs else "nettoye",
            "detail": (f"echec sur id {', '.join(echecs)}" if echecs
                       else f"{n_ok} doublon(s) desactive(s)")}


def main():
    parser = argparse.ArgumentParser(
        description="Nettoyage des doublons de tax registrations P2P")
    add_standard_args(parser)
    args = parser.parse_args()

    dry_run = not args.execute
    workers = max(1, args.workers)

    cfg = resolve_env(args, SCRIPT_DIR)
    print_header("Cleanup doublons tax regs P2P", cfg["env_label"],
                 cfg["base_url"], dry_run, workers)

    print(f"Lecture de '{cfg['input_file']}'")
    print(f"  (origine : {cfg['file_origin']})")
    ids = read_ids(cfg["input_file"], args.column)
    if not ids:
        sys.exit("[ERREUR] Aucun P2P ID exploitable.")
    if args.limit:
        ids = ids[:args.limit]
        print(f"MODE TEST : {len(ids)} premier(s) fournisseur(s).")
    print(f"{len(ids)} fournisseur(s) a traiter.\n")

    token   = get_token(cfg["base_url"], cfg["client_id"], cfg["client_secret"],
                        scopes=SCOPES_SUPPLIER)
    session = make_session(workers)

    results = run_parallel(
        ids,
        lambda i: process_supplier(session, cfg["base_url"], token, i, dry_run),
        workers=workers)

    counts = Counter(r["resultat"] for r in results)
    total_dup = sum(r["desactives"] for r in results)
    print_summary({"Nettoyes": counts.get("nettoye", 0),
                   "Sans doublon": counts.get("rien_a_faire", 0),
                   "Sans adresse": counts.get("sans_adresse", 0),
                   "Erreurs": counts.get("erreur", 0),
                   "Tax regs desactivees": total_dup}, dry_run)
    write_report(results, SCRIPT_DIR, "cleanup_p2p_duplicates", dry_run, args.output)

    if counts.get("erreur"):
        sys.exit(1)


if __name__ == "__main__":
    main()
