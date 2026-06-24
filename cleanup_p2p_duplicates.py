"""
Nettoyage doublons tax registrations P2P
-----------------------------------------
Coupa sync auto SIM -> P2P à la création de tax reg.
Le script bulk_update_sim.py avait aussi créé les tax regs P2P manuellement
=> 6 tax regs actives par fournisseur au lieu de 3.

Ce script détecte les doublons (même number + même local) sur chaque adresse P2P
et désactive celui avec le plus grand ID (le créé manuellement, le plus récent).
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

BASE_URL      = os.environ.get("COUPA_BASE_URL", "")
CLIENT_ID     = os.environ.get("COUPA_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("COUPA_CLIENT_SECRET", "")
DRY_RUN = False  # Passer à False pour appliquer


def get_token():
    resp = requests.post(f"{BASE_URL}/oauth2/token", data={
        "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
        "grant_type": "client_credentials",
        "scope": "core.supplier.read core.supplier.write core.common.read core.common.write",
    }, verify=False)
    if resp.status_code != 200:
        print(f"[ERREUR] Token: {resp.status_code} {resp.text[:200]}")
        sys.exit(1)
    print("Token obtenu.\n")
    return resp.json()["access_token"]


def deactivate_p2p_tax_reg(token, p2p_id, address_id, tr_id, number, dry_run):
    url = f"{BASE_URL}/api/suppliers/{p2p_id}"
    payload = {"supplier-addresses": [{"id": address_id,
               "tax-registrations": [{"id": tr_id, "active": False}]}]}
    if dry_run:
        print(f"    [DRY RUN] desactivation P2P tax reg id={tr_id} number={number}")
        return True
    resp = requests.put(url, data=json.dumps(payload),
                        headers={"Authorization": f"Bearer {token}",
                                 "Accept": "application/json",
                                 "Content-Type": "application/json"}, verify=False)
    if resp.status_code in (200, 201):
        print(f"    Desactive id={tr_id} number={number} (HTTP {resp.status_code})")
        return True
    print(f"    [ERREUR] id={tr_id}: HTTP {resp.status_code} {resp.text[:200]}")
    return False


def process_p2p(token, p2p_id, dry_run):
    resp = requests.get(f"{BASE_URL}/api/suppliers/{p2p_id}",
                        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                        verify=False)
    if resp.status_code != 200:
        print(f"  [ERREUR] GET P2P {p2p_id}: {resp.status_code}")
        return 0

    addrs = resp.json().get("supplier-addresses", [])
    if not addrs:
        print(f"  Aucune adresse P2P pour {p2p_id}")
        return 0

    addr = addrs[0]
    address_id = addr["id"]
    active_trs = [t for t in addr.get("tax-registrations", [])
                  if t.get("active") is True or str(t.get("active","")).lower() == "true"]

    print(f"  P2P {p2p_id} | adresse id={address_id} | {len(active_trs)} tax reg(s) active(s)")

    # Grouper par (number, local) pour trouver les doublons
    groups = {}
    for t in active_trs:
        key = (t.get("number"), t.get("local"))
        groups.setdefault(key, []).append(t)

    deactivated = 0
    for (number, local), entries in groups.items():
        if len(entries) < 2:
            continue
        # Garder le plus petit ID (sync auto SIM), désactiver les suivants
        entries_sorted = sorted(entries, key=lambda x: x.get("id", 0))
        kept = entries_sorted[0]
        duplicates = entries_sorted[1:]
        print(f"    Doublon detecte: number={number}, local={local}")
        print(f"      Conserve  : id={kept.get('id')}")
        for dup in duplicates:
            print(f"      Desactive : id={dup.get('id')}")
            ok = deactivate_p2p_tax_reg(token, p2p_id, address_id,
                                        dup.get("id"), number, dry_run)
            if ok:
                deactivated += 1

    if deactivated == 0:
        print(f"    Aucun doublon trouve.")
    return deactivated


def main():
    parser = argparse.ArgumentParser(description="Nettoyage doublons tax registrations P2P")
    parser.add_argument("--file", required=True,
                        help="Chemin vers le fichier Excel d'entrée (ex: Test_suppliers.xlsx)")
    parser.add_argument("--dry-run", action="store_true", default=DRY_RUN,
                        help="Simulation sans écriture (défaut: DRY_RUN constant)")
    args = parser.parse_args()

    dry_run = args.dry_run

    print(f"{'='*60}")
    print(f"  Cleanup doublons P2P -- {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"  DRY_RUN={dry_run}  |  Cible : {BASE_URL}")
    print(f"{'='*60}\n")

    input_path = args.file
    try:
        df = pd.read_excel(input_path)
    except PermissionError:
        tmp = os.path.join(tempfile.gettempdir(), "sim_input_tmp.xlsx")
        shutil.copy2(input_path, tmp)
        df = pd.read_excel(tmp)

    df = df.where(pd.notnull(df), None)
    token = get_token()

    total_deactivated = 0
    for _, row in df.iterrows():
        p2p_id = str(row.iloc[1]).strip()
        if not p2p_id or p2p_id.lower() in ("none", "nan", ""):
            continue
        n = process_p2p(token, p2p_id, dry_run)
        total_deactivated += n

    print(f"\n{'='*60}")
    print(f"Total desactivations : {total_deactivated}")
    if dry_run:
        print("Rappel : DRY_RUN=True -- rien n'a ete modifie.")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
