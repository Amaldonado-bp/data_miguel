"""
update_invoice_po_line.py
Bulk-update Coupa invoice lines: link each invoice line to its PO line via the Coupa REST API.

Usage:
    python update_invoice_po_line.py \
        --url   https://client.coupahost.com \
        --client-id     <CLIENT_ID> \
        --client-secret <CLIENT_SECRET> \
        --file  input.csv \
        [--sep  ,] \
        [--dry-run] \
        [--output results.csv]

Required CSV columns (column names are case-insensitive):
    invoice_line_id   Coupa internal ID of the invoice line to update
    po_line_id        Coupa internal ID of the PO line to link

Flow per row:
    1. GET /api/invoices?invoice-lines[id]={invoice_line_id}  →  find invoice header ID
    2. PUT /api/invoices/{invoice_header_id}  with XML body   →  set order-line ID
"""

import argparse
import sys
import urllib3
from datetime import datetime

import pandas as pd
import requests

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SCOPES = "core.invoice.read core.invoice.write"


# ─────────────────────────────────────────────────────────────
# AUTH
# ─────────────────────────────────────────────────────────────
def get_token(base_url: str, client_id: str, client_secret: str) -> str:
    r = requests.post(
        f"{base_url}/oauth2/token",
        data={
            "client_id":     client_id,
            "client_secret": client_secret,
            "grant_type":    "client_credentials",
            "scope":         SCOPES,
        },
        verify=False,
        timeout=15,
    )
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} — {r.text[:200]}")
    return r.json()["access_token"]


# ─────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────
def _json_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept":        "application/json",
    }


def _xml_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type":  "application/xml",
        "Accept":        "application/xml",
    }


# ─────────────────────────────────────────────────────────────
# API CALLS
# ─────────────────────────────────────────────────────────────
def find_invoice_header_id(base_url: str, token: str, invoice_line_id: str):
    """Return (invoice_header_id, error_message)."""
    r = requests.get(
        f"{base_url}/api/invoices",
        params={
            "invoice-lines[id]": invoice_line_id,
            "fields":            '["id"]',
        },
        headers=_json_headers(token),
        verify=False,
        timeout=15,
    )
    if r.status_code != 200:
        return None, f"GET /invoices → HTTP {r.status_code}: {r.text[:200]}"
    data = r.json()
    if not data:
        return None, "No invoice found for this invoice line ID"
    return str(data[0]["id"]), None


def update_order_line(
    base_url: str,
    token: str,
    invoice_header_id: str,
    invoice_line_id: str,
    po_line_id: str,
    dry_run: bool,
):
    """PUT invoice line to set order-line ID. Returns (success, message)."""
    xml_body = (
        '<invoice-header>\n'
        '  <invoice-lines type="array">\n'
        '    <invoice-line>\n'
        f'      <id type="integer">{invoice_line_id}</id>\n'
        '      <order-line>\n'
        f'        <id type="integer">{po_line_id}</id>\n'
        '      </order-line>\n'
        '    </invoice-line>\n'
        '  </invoice-lines>\n'
        '</invoice-header>'
    )

    if dry_run:
        return True, f"[DRY RUN] PUT /api/invoices/{invoice_header_id}\n{xml_body}"

    r = requests.put(
        f"{base_url}/api/invoices/{invoice_header_id}",
        params={"fields": '["id"]'},
        data=xml_body.encode("utf-8"),
        headers=_xml_headers(token),
        verify=False,
        timeout=15,
    )
    if r.status_code in (200, 201):
        return True, f"HTTP {r.status_code}"
    return False, f"HTTP {r.status_code}: {r.text[:300]}"


# ─────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="Bulk-update Coupa invoice lines: link each to its PO line."
    )
    parser.add_argument("--url",           required=True, help="Coupa instance URL")
    parser.add_argument("--client-id",     required=True, help="OAuth2 Client ID")
    parser.add_argument("--client-secret", required=True, help="OAuth2 Client Secret")
    parser.add_argument("--file",          required=True, help="Input CSV path")
    parser.add_argument("--sep",           default=",",   help="CSV separator (default: ',')")
    parser.add_argument("--dry-run",       action="store_true",
                        help="Simulate: authenticate and show requests, but do NOT write to Coupa")
    parser.add_argument("--output",        default="",
                        help="Output CSV path (default: auto-generated with timestamp)")
    args = parser.parse_args()

    base_url = args.url.rstrip("/")

    # ── Load CSV ──
    try:
        df = pd.read_csv(args.file, sep=args.sep, dtype=str, encoding="utf-8-sig")
    except Exception as exc:
        sys.exit(f"Cannot read CSV: {exc}")

    # Normalize column names: lowercase, strip, replace spaces/dashes with _
    df.columns = [
        c.strip().lower().replace(" ", "_").replace("-", "_")
        for c in df.columns
    ]

    missing = [c for c in ("invoice_line_id", "po_line_id") if c not in df.columns]
    if missing:
        sys.exit(
            f"Missing column(s) in CSV: {missing}\n"
            f"Detected columns: {list(df.columns)}"
        )

    df = df.dropna(subset=["invoice_line_id", "po_line_id"])
    df["invoice_line_id"] = df["invoice_line_id"].str.strip()
    df["po_line_id"]      = df["po_line_id"].str.strip()
    df = df[df["invoice_line_id"] != ""]
    df = df[df["po_line_id"]      != ""]
    df = df.reset_index(drop=True)

    print(f"Loaded {len(df)} rows from {args.file}")
    if args.dry_run:
        print("DRY RUN — no data will be written to Coupa.\n")

    # ── Authenticate ──
    print("Authenticating…", end=" ", flush=True)
    try:
        token = get_token(base_url, args.client_id, args.client_secret)
    except Exception as exc:
        sys.exit(f"\nAuthentication failed: {exc}")
    print("OK\n")

    # ── Process rows ──
    results = []
    n_total = len(df)

    for i, row in df.iterrows():
        inv_line_id = row["invoice_line_id"]
        po_line_id  = row["po_line_id"]

        prefix = f"[{i + 1}/{n_total}] inv_line={inv_line_id}  po_line={po_line_id}"

        # Step 1 — find invoice header
        inv_hdr_id, err = find_invoice_header_id(base_url, token, inv_line_id)
        if err:
            print(f"{prefix}  → SKIP ({err})")
            results.append({
                "invoice_line_id":   inv_line_id,
                "po_line_id":        po_line_id,
                "invoice_header_id": "",
                "status":            "skipped",
                "detail":            err,
            })
            continue

        # Step 2 — PUT update
        try:
            ok, msg = update_order_line(
                base_url, token, inv_hdr_id, inv_line_id, po_line_id, args.dry_run
            )
        except Exception as exc:
            ok, msg = False, str(exc)

        status = "ok" if ok else "error"
        tag    = "OK " if ok else "ERR"
        print(f"{prefix}  invoice_header={inv_hdr_id}  → {tag}  {msg if not ok else ''}")

        results.append({
            "invoice_line_id":   inv_line_id,
            "po_line_id":        po_line_id,
            "invoice_header_id": inv_hdr_id,
            "status":            status,
            "detail":            msg,
        })

    # ── Summary ──
    n_ok   = sum(1 for r in results if r["status"] == "ok")
    n_err  = sum(1 for r in results if r["status"] == "error")
    n_skip = sum(1 for r in results if r["status"] == "skipped")
    print(f"\n{'─' * 60}")
    print(f"Done — {n_ok} OK · {n_err} errors · {n_skip} skipped")
    if args.dry_run:
        print("(DRY RUN — nothing was written to Coupa)")

    # ── Save results ──
    out_path = args.output or f"results_invoice_po_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    pd.DataFrame(results).to_csv(out_path, index=False)
    print(f"Results saved → {out_path}")


if __name__ == "__main__":
    main()
