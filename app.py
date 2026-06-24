"""
Miguel for Coupa — Supplier data upload for Coupa SIM
BearingPoint
"""

import streamlit as st
import pandas as pd
import requests
import json
import urllib3
import re
import io
import os
import base64
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

try:
    from PIL import Image, ImageOps
    _PIL = True
except ImportError:
    _PIL = False

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# ─────────────────────────────────────────────────────────────
# ASSETS
# ─────────────────────────────────────────────────────────────
def _b64(filename):
    path = os.path.join(SCRIPT_DIR, filename)
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()

def _make_favicon():
    if not _PIL:
        return None
    path = os.path.join(SCRIPT_DIR, "static", "BearingPoint_logo.png")
    if not os.path.exists(path):
        return None
    size = 64
    bg = Image.new("RGBA", (size, size), (255, 61, 71, 255))
    logo = Image.open(path).convert("RGBA")
    # Scale logo to fit with padding
    logo.thumbnail((46, 46), Image.LANCZOS)
    x = (size - logo.width) // 2
    y = (size - logo.height) // 2
    bg.paste(logo, (x, y), logo)
    return bg

def _img_tag(filename, height, style=""):
    b64 = _b64(filename)
    if not b64:
        return ""
    return (f'<img src="data:image/png;base64,{b64}" height="{height}" '
            f'style="display:block;{style}">')

# ─────────────────────────────────────────────────────────────
# PAGE CONFIG
# ─────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Miguel for Coupa",
    page_icon=_make_favicon() or "🔴",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─────────────────────────────────────────────────────────────
# CSS — minimal, only what's needed
# ─────────────────────────────────────────────────────────────
st.markdown("""
<style>
/* ── Streamlit chrome ── */
#MainMenu, footer, [data-testid="stDecoration"] { visibility: hidden; }
[data-testid="stHeaderActionElements"] { display: none !important; }
[data-testid="stIFrame"] { height: 0 !important; min-height: 0 !important; padding: 0 !important; margin: 0 !important; overflow: hidden !important; border: none !important; }
[data-testid="stHeader"] { display: none !important; }
/* Hide Streamlit sidebar entirely — replaced by custom nav */
[data-testid="stSidebar"], [data-testid="stExpandSidebarButton"] { display: none !important; }

/* ── Font ── */
html, body, [class*="css"] {
    font-family: Calibri, "Helvetica Neue", Arial, sans-serif;
}

/* ── Top bar ── */
.bp-topbar {
    position: fixed; top: 0; left: 0; right: 0; height: 52px;
    background: #ffffff; border-bottom: 1px solid #e8e2de;
    display: flex; align-items: center; padding: 0 28px;
    z-index: 1000; box-shadow: 0 1px 4px rgba(0,0,0,.05);
}

/* ── Deploy button ── */
[data-testid="stAppDeployButton"] {
    position: fixed !important; right: 180px !important; top: 8px !important; z-index: 99 !important;
}

/* ── Main container ── */
.main .block-container {
    padding-top: 62px !important;
    margin-top: 0 !important;
    margin-left: 54px !important;
    padding-bottom: 5rem;
    max-width: 1060px;
}

/* ── Active tab underline ── */
.stTabs [aria-selected="true"] { border-bottom: 3px solid #FF3D47 !important; color: #1a1a1a !important; }

/* ── Primary button ── */
.stButton > button[kind="primary"] { background-color: #FF3D47; color: white; border: none; border-radius: 4px; }
.stButton > button[kind="primary"]:hover:not(:disabled) { background-color: #d42e37; color: white; border: none; }
.stButton > button[kind="primary"]:disabled { background-color: #ccc; color: #888; }

/* ── Download button ── */
.stDownloadButton > button { border: 1px solid #FF3D47; color: #FF3D47; background: transparent; border-radius: 4px; }
.stDownloadButton > button:hover { background-color: #FF3D47; color: white; }

/* ── Progress bar ── */
.stProgress > div > div { background-color: #FF3D47; }

/* ── Fixed footer ── */
.bp-footer {
    position: fixed; bottom: 0; left: 0; right: 0; height: 36px; background: #330000;
    display: flex; align-items: center; justify-content: space-between; padding: 0 20px; z-index: 9999;
}
.bp-footer span { font-size: 11px; color: rgba(255,255,255,0.45); letter-spacing: 0.03em; }
.bp-footer img { pointer-events: none; -webkit-user-drag: none; user-select: none; }

/* ── Custom nav ── */
.cn-toggle, .cn-api-toggle { display: none; }
.cn-nav {
    position: fixed; top: 52px; left: 0; bottom: 36px;
    width: 54px; background: #F0EBE8; border-right: 1px solid #ddd;
    z-index: 9999; display: flex; flex-direction: column;
    padding: 8px 0; gap: 2px; transition: width 0.2s ease; overflow: hidden;
}
.cn-toggle:checked ~ .cn-nav,
.cn-api-toggle:checked ~ .cn-nav { width: 240px; overflow: visible; }
.cn-btn { display:flex;align-items:center;justify-content:center;width:42px;height:42px;margin:0 6px 6px;border-radius:8px;cursor:pointer;color:#777;transition:background .15s,color .15s; }
.cn-btn:hover { background:rgba(0,0,0,.07);color:#333; }
.cn-item,.cn-item:link,.cn-item:visited { display:flex;align-items:center;height:42px;margin:0 6px;border-radius:8px;flex-shrink:0;text-decoration:none!important;color:#777!important;white-space:nowrap;overflow:hidden;transition:background .15s,color .15s; }
.cn-item:hover { background:rgba(255,61,71,.12);color:#FF3D47!important; }
.cn-item.active,.cn-item.active:link,.cn-item.active:visited { background:rgba(255,61,71,.18);color:#FF3D47!important; }
.cn-icon { width:42px;height:42px;flex-shrink:0;display:flex;align-items:center;justify-content:center; }
.cn-label { font-size:14px;font-weight:500;padding-left:2px;opacity:0;transition:opacity .15s .05s;pointer-events:none; }
.cn-toggle:checked ~ .cn-nav .cn-label,
.cn-api-toggle:checked ~ .cn-nav .cn-label { opacity:1;pointer-events:auto; }
/* Gear */
.cn-gear { display:flex;align-items:center;height:42px;margin:0 6px;border-radius:8px;flex-shrink:0;cursor:pointer;color:#777!important;white-space:nowrap;overflow:hidden;transition:background .15s,color .15s; }
.cn-gear:hover { background:rgba(255,61,71,.12);color:#FF3D47!important; }
.cn-api-toggle:checked ~ .cn-nav .cn-gear { background:rgba(255,61,71,.18);color:#FF3D47!important; }
/* API form */
.cn-api-form { display:none;flex-direction:column;gap:5px;padding:4px 8px 10px; }
.cn-api-toggle:checked ~ .cn-nav .cn-api-form { display:flex; }
.cn-fl { font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:#7a6e65; }
.cn-api-form input[type=text],.cn-api-form input[type=password] {
    padding:5px 7px;border:1px solid #c5bdb7;border-radius:4px;
    font-size:12px;background:#fff;width:100%;
    pointer-events:all!important;user-select:text!important;
    -webkit-user-select:text!important;cursor:text!important;
}
.cn-api-form input:focus { outline:2px solid #FF3D47;border-color:#FF3D47; }
.cn-submit { background:#FF3D47;color:#fff;border:none;border-radius:4px;padding:7px 0;font-size:12px;font-weight:600;cursor:pointer;width:100%;margin-top:2px; }
.cn-submit:hover { background:#d42e37; }
.cn-api-status { font-size:11px;margin-top:2px; }
</style>
""", unsafe_allow_html=True)

# Footer HTML — computed once, reused on every page
_flogo_b64 = _b64(os.path.join("static", "BearingPoint_logo.png")) or ""
_flogo_el  = (f'<img src="data:image/png;base64,{_flogo_b64}" '
              f'style="height:18px;filter:brightness(0) invert(1);opacity:0.8;">'
              if _flogo_b64 else "")
_FOOTER_HTML = f"""
<div class="bp-footer">
    {_flogo_el}
    <span>© 2026 BearingPoint &nbsp;·&nbsp; All rights reserved</span>
    <span style="width:18px;"></span>
</div>
"""

# ─────────────────────────────────────────────────────────────
# SESSION STATE
# ─────────────────────────────────────────────────────────────
for k, v in {
    "token": None, "base_url": "", "connected": False,
    "df": None, "col_mapping": {}, "update_flags": {},
    "results": [], "page": "Home", "connect_error": "",
}.items():
    if k not in st.session_state:
        st.session_state[k] = v

# Handle navigation from mini nav icon clicks (query param ?nav=xxx)
_NAV_MAP = {
    "home": "Home",
    "cleansing": "Supplier Data Cleansing",
    "migration": "Supplier Data Upload",
}
_nav_qp = st.query_params.get("nav")
if _nav_qp and _nav_qp in _NAV_MAP:
    st.session_state.page = _NAV_MAP[_nav_qp]
    st.query_params.clear()


# ─────────────────────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────────────────────
COUNTRY_CODES = {
    "FRANCE": "FR", "ALLEMAGNE": "DE", "GERMANY": "DE",
    "ESPAGNE": "ES", "SPAIN": "ES", "ITALIE": "IT", "ITALY": "IT",
    "ROYAUME-UNI": "GB", "UK": "GB", "BELGIQUE": "BE", "BELGIUM": "BE",
    "SUISSE": "CH", "SWITZERLAND": "CH", "PAYS-BAS": "NL",
    "NETHERLANDS": "NL", "PORTUGAL": "PT", "AUTRICHE": "AT",
    "AUSTRIA": "AT", "POLOGNE": "PL", "POLAND": "PL",
    "USA": "US", "ETATS-UNIS": "US", "UNITED STATES": "US",
}
SCOPES = " ".join([
    "core.supplier_information_sites.read",
    "core.supplier_information_sites.write",
    "core.supplier_information_tax_registrations.delete",
    "core.supplier_information_tax_registrations.read",
    "core.supplier_information_tax_registrations.write",
    "core.supplier.read", "core.supplier.write",
    "core.common.read", "core.common.write",
])
NONE_OPTION      = "- not mapped -"

# ─────────────────────────────────────────────────────────────
# API HELPERS
# ─────────────────────────────────────────────────────────────
def _h(token, ct=True):
    h = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if ct: h["Content-Type"] = "application/json"
    return h

def _is_active(t):
    if not isinstance(t, dict): return False
    raw = t.get("active")
    return raw is True or str(raw).lower() == "true"

def _val(d, *keys):
    for key in keys:
        for k in (key, key.replace("_", "-")):
            if k in d: return d[k]
    return None

def _sv(row, col):
    if not col or col not in row.index: return None
    v = row[col]
    if v is None or (isinstance(v, float) and pd.isna(v)): return None
    return str(v).strip() or None

def api_get_token(base_url, client_id, secret):
    try:
        r = requests.post(f"{base_url}/oauth2/token", data={
            "client_id": client_id, "client_secret": secret,
            "grant_type": "client_credentials", "scope": SCOPES,
        }, verify=False, timeout=15)
        if r.status_code == 200: return r.json().get("access_token"), None
        return None, f"HTTP {r.status_code}: {r.text[:200]}"
    except Exception as e:
        return None, str(e)

# Restore session from saved token (when Streamlit session resets after page navigation)
if st.query_params.get("api_restore") == "1":
    _rt = st.query_params.get("rt", "")
    _ru = st.query_params.get("ru", "").rstrip("/")
    _rn = st.query_params.get("rn", "")
    if _rt and _ru:
        st.session_state.token     = _rt
        st.session_state.base_url  = _ru
        st.session_state.connected = True
        st.session_state.connect_error = ""
        if _rn and _rn in _NAV_MAP:
            st.session_state.page = _NAV_MAP[_rn]
    st.query_params.clear()

# Handle API connection submitted from the nav form (placed here, after api_get_token is defined)
if st.query_params.get("api_connect") == "1":
    _nav_page = st.query_params.get("nav_page", "home")
    _aurl_raw = st.query_params.get("api_url", "").strip()
    _hostname = _aurl_raw.split("://")[-1].strip("/") if "://" in _aurl_raw else ""
    _aurl = _aurl_raw.rstrip("/") if _hostname else ""
    _acid = st.query_params.get("api_cid", "")
    _asec = st.query_params.get("api_sec", "")
    if _aurl and _acid and _asec:
        _tok, _err = api_get_token(_aurl, _acid, _asec)
        if _tok:
            st.session_state.token     = _tok
            st.session_state.base_url  = _aurl
            st.session_state.connected = True
            st.session_state.connect_error = ""
        else:
            st.session_state.connected = False
            st.session_state.connect_error = _err or "Connection failed"
    else:
        st.session_state.connect_error = "Please enter a valid URL, Client ID and Secret."
    if _nav_page and _nav_page in _NAV_MAP:
        st.session_state.page = _NAV_MAP[_nav_page]
    st.query_params.clear()
    st.query_params["api_state"] = "1"

SIM_FIELDS = (
    '["id","status","name","display_name",{"custom_fields":["ls_internal_contact"]},'
    '{"supplier_information_addresses":["id","kind","street_address","street_address2",'
    '"city","postal_code",{"country":["id","code","name"]},'
    '{"supplier_information_tax_registrations":["id","number","active","local"]}]}]'
)

def api_get_sim_id(base_url, token, p2p_id):
    r = requests.get(f"{base_url}/api/supplier_information",
        params={"supplier_id": int(p2p_id), "fields": '["id","name","status"]'},
        headers=_h(token, False), verify=False, timeout=15)
    if r.status_code != 200: return None, None, f"HTTP {r.status_code}"
    data = r.json()
    if not data: return None, None, "No SIM record found"
    return data[0]["id"], data[0].get("name", ""), None

def api_get_sim(base_url, token, sim_id):
    return requests.get(f"{base_url}/api/supplier_information/{sim_id}",
        params={"fields": SIM_FIELDS}, headers=_h(token, False), verify=False, timeout=15)

def api_update_sim(base_url, token, sim_id, addr_id,
                   name, dname, street, city, postal, cc, dry_run):
    if dry_run: return True, "Simulation"
    payload = {}
    if name:  payload["name"]         = name
    if dname: payload["display-name"] = dname
    if any([street, city, postal, cc]):
        a = {"id": addr_id, "street-address2": ""}
        if street: a["street-address"] = street
        if city:   a["city"]           = city
        if postal: a["postal-code"]    = postal
        if cc:     a["country"]        = {"code": cc}
        payload["supplier-information-addresses"] = [a]
    r = requests.put(f"{base_url}/api/supplier_information/{sim_id}",
        data=json.dumps(payload), headers=_h(token), verify=False, timeout=15)
    if r.status_code in (200, 201): return True, f"HTTP {r.status_code}"
    err = r.text.lower()
    if "owner" in err or "ls-internal-contact" in err or "ls_internal_contact" in err:
        payload["custom-fields"] = {"ls-internal-contact": ""}
        r2 = requests.put(f"{base_url}/api/supplier_information/{sim_id}",
            data=json.dumps(payload), headers=_h(token), verify=False, timeout=15)
        if r2.status_code in (200, 201): return True, f"HTTP {r2.status_code} (owner cleared)"
        return False, f"HTTP {r2.status_code}: {r2.text[:250]}"
    return False, f"HTTP {r.status_code}: {r.text[:250]}"

def api_deact_sim_tr(base_url, token, tr_id, dry_run):
    if dry_run: return True
    r = requests.put(f"{base_url}/api/supplier_information_tax_registrations/{tr_id}",
        data=json.dumps({"id": tr_id, "active": False}),
        headers=_h(token), verify=False, timeout=10)
    return r.status_code in (200, 201)

def api_create_sim_tr(base_url, token, sim_id, addr_id, number, local, dry_run):
    if dry_run: return True, "Simulation"
    r = requests.post(f"{base_url}/api/supplier_information_tax_registrations",
        data=json.dumps({"number": number, "supplier-information-address-id": addr_id,
            "supplier-information-id": sim_id, "active": True,
            "local": local, "country": {"code": "FR"}}),
        headers=_h(token), verify=False, timeout=10)
    if r.status_code in (200, 201): return True, r.json().get("id", "?")
    return False, r.text[:200]

def api_get_p2p(base_url, token, p2p_id):
    return requests.get(f"{base_url}/api/suppliers/{p2p_id}",
        headers=_h(token, False), verify=False, timeout=15)

def api_deact_p2p_tr(base_url, token, p2p_id, addr_id, tr_id, dry_run):
    if dry_run: return True
    r = requests.put(f"{base_url}/api/suppliers/{p2p_id}",
        data=json.dumps({"supplier-addresses": [{"id": addr_id,
            "tax-registrations": [{"id": tr_id, "active": False}]}]}),
        headers=_h(token), verify=False, timeout=10)
    return r.status_code in (200, 201)

def api_create_p2p_tr(base_url, token, p2p_id, addr_id, number, local, dry_run):
    if dry_run: return True
    r = requests.put(f"{base_url}/api/suppliers/{p2p_id}",
        data=json.dumps({"supplier-addresses": [{"id": addr_id,
            "tax-registrations": [{"number": number, "active": True,
                "local": local, "country": {"code": "FR"}}]}]}),
        headers=_h(token), verify=False, timeout=10)
    return r.status_code in (200, 201)

def api_deactivate_p2p(base_url, token, p2p_id, dry_run):
    if dry_run: return True, "Simulation"
    r = requests.put(f"{base_url}/api/suppliers/{p2p_id}",
        data=json.dumps({"status": "inactive"}),
        headers=_h(token), verify=False, timeout=15)
    if r.status_code in (200, 201): return True, f"HTTP {r.status_code}"
    return False, f"HTTP {r.status_code}: {r.text[:250]}"

# ─────────────────────────────────────────────────────────────
# COLUMN AUTO-DETECTION
# ─────────────────────────────────────────────────────────────
_PAT = {
    "p2p_id":       [r'p2p.*id', r'coupa.*p2p', r'id.*p2p', r'p2p\b', r'coupa.*id', r'supplier.*id'],
    "name":         [r'^name$', r'^nom$', r'raison.{0,5}sociale'],
    "display_name": [r'display.{0,5}name', r'nom.{0,5}affich'],
    "street":       [r'adresse.{0,5}(n|rue|1)', r'^rue$', r'^street', r'adresse\b'],
    "city":         [r'^ville$', r'^city$'],
    "postal":       [r'code.{0,5}postal', r'postal.{0,5}code', r'\bcp\b', r'zip'],
    "country":      [r'^pays$', r'^country$'],
    "tva":          [r'\btva\b', r'\bvat\b'],
    "siren":        [r'\bsiren\b'],
    "siret":        [r'\bsiret\b'],
    "active":       [r'\bactive\b', r'\bactif\b', r'\bactiv\b'],
}

_INACTIVE_VALUES = {"no", "non", "false", "0"}

def auto_map(df):
    result = {}
    for field, pats in _PAT.items():
        found = None
        for pat in pats:
            for col in df.columns:
                if re.search(pat, str(col).lower()):
                    found = col; break
            if found: break
        result[field] = found
    return result

# ─────────────────────────────────────────────────────────────
# CORE PROCESSING
# ─────────────────────────────────────────────────────────────
def process_one(base_url, token, p2p_id, mapping, row, flags, dry_run):
    log, errors = [], []
    sim_id, sim_name, err = api_get_sim_id(base_url, token, p2p_id)
    if err: return False, {"error": f"SIM lookup: {err}"}
    log.append(f"SIM {sim_id} - {sim_name}")
    r = api_get_sim(base_url, token, sim_id)
    if r.status_code != 200: return False, {"error": f"GET SIM: HTTP {r.status_code}"}
    sim = r.json()
    addrs = _val(sim, "supplier_information_addresses") or []
    if not isinstance(addrs, list): addrs = [addrs]
    primary = next((a for a in addrs if str(_val(a, "kind") or "").lower() == "primary"), None)
    sim_addr = primary or (addrs[0] if addrs else None)
    if not sim_addr: return False, {"error": "No SIM address"}
    sim_addr_id = _val(sim_addr, "id")
    trs_raw = _val(sim_addr, "supplier_information_tax_registrations") or []
    if not isinstance(trs_raw, list): trs_raw = [trs_raw]
    sim_active = [t for t in trs_raw if _is_active(t)]
    r2 = api_get_p2p(base_url, token, p2p_id)
    if r2.status_code != 200: return False, {"error": f"GET P2P: HTTP {r2.status_code}"}
    p2p_addrs   = r2.json().get("supplier-addresses", [])
    p2p_addr    = p2p_addrs[0] if p2p_addrs else None
    p2p_addr_id = p2p_addr.get("id") if p2p_addr else None
    p2p_active  = [t for t in (p2p_addr.get("tax-registrations", []) if p2p_addr else []) if _is_active(t)]
    active_raw = _sv(row, mapping.get("active"))
    should_deactivate = bool(active_raw and active_raw.strip().lower() in _INACTIVE_VALUES)
    tva   = _sv(row, mapping.get("tva"))
    siren = _sv(row, mapping.get("siren"))
    siret = _sv(row, mapping.get("siret"))
    str_  = _sv(row, mapping.get("street"))
    city  = _sv(row, mapping.get("city"))
    post  = _sv(row, mapping.get("postal"))
    raw_c = _sv(row, mapping.get("country"))
    cc    = COUNTRY_CODES.get(raw_c.upper(), "FR") if raw_c else None
    name  = _sv(row, mapping.get("name"))         if flags.get("name")         else None
    dname = _sv(row, mapping.get("display_name")) if flags.get("display_name") else None
    if flags.get("tax_reg") and sim_active:
        n = sum(api_deact_sim_tr(base_url, token, _val(t, "id"), dry_run) for t in sim_active)
        log.append(f"SIM: {n}/{len(sim_active)} tax registrations deactivated")
    if flags.get("tax_reg") and p2p_active and p2p_addr_id:
        n = sum(api_deact_p2p_tr(base_url, token, p2p_id, p2p_addr_id, t.get("id"), dry_run) for t in p2p_active)
        log.append(f"P2P: {n}/{len(p2p_active)} tax registrations deactivated")
    do_addr = flags.get("address") and any([str_, city, post, cc])
    if do_addr or name or dname:
        ok, msg = api_update_sim(base_url, token, sim_id, sim_addr_id,
                                 name, dname,
                                 str_ if do_addr else None, city if do_addr else None,
                                 post if do_addr else None, cc   if do_addr else None,
                                 dry_run)
        if not ok: return False, {"error": f"SIM update: {msg}"}
        log.append("SIM updated: " + ", ".join(filter(None, [
            "address" if do_addr else None,
            "name"    if name    else None,
            "display name" if dname else None])))
    if flags.get("tax_reg"):
        for num, local, label in [(tva, False, "VAT"), (siren, True, "SIREN"), (siret, True, "SIRET")]:
            if num:
                ok, info = api_create_sim_tr(base_url, token, sim_id, sim_addr_id, num, local, dry_run)
                log.append(f"SIM {label}: {'created' if ok else 'failed'} ({num})")
                if not ok: errors.append(f"SIM {label}: {info}")
    if flags.get("tax_reg") and p2p_addr_id:
        r3 = api_get_p2p(base_url, token, p2p_id)
        existing = set()
        if r3.status_code == 200:
            for a in r3.json().get("supplier-addresses", []):
                for t in a.get("tax-registrations", []):
                    if _is_active(t): existing.add((t.get("number"), t.get("local")))
        for num, local, label in [(tva, False, "VAT"), (siren, True, "SIREN"), (siret, True, "SIRET")]:
            if not num: continue
            if (num, local) in existing:
                log.append(f"P2P {label}: auto-synced")
            else:
                ok = api_create_p2p_tr(base_url, token, p2p_id, p2p_addr_id, num, local, dry_run)
                log.append(f"P2P {label}: {'created' if ok else 'failed'} ({num})")
                if not ok: errors.append(f"P2P {label}")
    if should_deactivate:
        ok, msg = api_deactivate_p2p(base_url, token, p2p_id, dry_run)
        log.append(f"P2P: {'deactivated' if ok else 'deactivation failed'} (active={active_raw})")
        if not ok: errors.append(f"P2P deactivation: {msg}")
    return len(errors) == 0, {"sim_id": sim_id, "sim_name": sim_name, "log": log, "errors": errors}


# Page from session state (sidebar removed, nav custom handles navigation)
page = st.session_state.get("page", "Home")

# Intercept window-level events in capture phase so React never sees them
# for inputs inside the API form — the ONLY reliable way in Streamlit
_py_connected = str(st.session_state.get("connected", False)).lower()
_py_token     = st.session_state.get("token", "") or ""
_py_base_url  = st.session_state.get("base_url", "") or ""
_NAV_REVERSE  = {v: k for k, v in _NAV_MAP.items()}
_py_nav_key   = _NAV_REVERSE.get(page, "home")

st.iframe(f"""<script>
(function() {{
  var LS  = parent.localStorage;
  var SS  = parent.sessionStorage;
  var KEY = '__bsync_api_';
  var pyConnected = {_py_connected};
  var pyToken     = "{_py_token}";
  var pyUrl       = "{_py_base_url}";
  var pyNavKey    = "{_py_nav_key}";

  if (pyConnected && pyToken) {{
    SS.setItem('__bsync_tok', pyToken);
    SS.setItem('__bsync_url', pyUrl);
    SS.setItem('__bsync_nav', pyNavKey);
  }}

  if (!pyConnected && !parent.location.search.includes('api_restore')) {{
    var saved_tok = SS.getItem('__bsync_tok');
    var saved_url = SS.getItem('__bsync_url');
    var saved_nav = SS.getItem('__bsync_nav') || 'home';
    if (saved_tok && saved_url && saved_url.length > 8) {{
      parent.location.href = '?api_restore=1&rn=' + saved_nav + '&rt=' + encodeURIComponent(saved_tok) + '&ru=' + encodeURIComponent(saved_url);
      return;
    }}
  }}

  if (!pyConnected && !pyToken) {{
    SS.removeItem('__bsync_tok');
    SS.removeItem('__bsync_url');
    SS.removeItem('__bsync_nav');
  }}
}})();
</script>""", height=1)

st.iframe("""<script>
(function() {
  var LS = parent.localStorage;
  var SS = parent.sessionStorage;
  var KEY = '__bsync_api_';

  var EVTS = ['mousedown','mouseup','click','keydown','keyup','keypress','input','focus'];
  EVTS.forEach(function(evt) {
    parent.window.addEventListener(evt, function(e) {
      var t = e.target;
      if (t && t.tagName === 'INPUT' && t.closest && t.closest('.cn-api-form')) {
        e.stopPropagation();
        if (evt === 'mousedown') { setTimeout(function(){ t.focus(); }, 0); }
      }
    }, true);
  });

  parent.window.addEventListener('input', function(e) {
    var t = e.target;
    if (t && t.tagName === 'INPUT' && t.name && t.closest && t.closest('.cn-api-form')) {
      var store = t.name === 'api_sec' ? SS : LS;
      store.setItem(KEY + t.name, t.value);
    }
  }, true);

  function restoreValues() {
    var form = parent.document.querySelector('.cn-api-form');
    if (!form) { setTimeout(restoreValues, 60); return; }
    ['api_url','api_cid','api_sec'].forEach(function(name) {
      var store = name === 'api_sec' ? SS : LS;
      var saved = store.getItem(KEY + name);
      var inp   = form.querySelector('[name="' + name + '"]');
      if (saved !== null && inp) inp.value = saved;
    });
  }
  restoreValues();

  function watchHamburger() {
    var hb = parent.document.getElementById('cn-toggle');
    if (!hb) { setTimeout(watchHamburger, 100); return; }
    hb.addEventListener('change', function() {
      if (!this.checked) {
        var api = parent.document.getElementById('cn-api');
        if (api && api.checked) api.checked = false;
      }
    });
  }
  watchHamburger();

  if (parent.location.search.includes('api_state=1')) {
    SS.removeItem(KEY+'api_sec');
    function openAccordion() {
      var cb = parent.document.getElementById('cn-api');
      if (cb) { cb.checked = true; restoreValues(); }
      else    { setTimeout(openAccordion, 100); }
    }
    setTimeout(openAccordion, 200);
  }
})();
</script>""", height=1)

# ═════════════════════════════════════════════════════════════
# TOP BAR — titre fixe, toujours visible
# ═════════════════════════════════════════════════════════════
_tb_logo = _img_tag(os.path.join("static", "BearingPoint_logo_full.png"), 14, "opacity:.7;")
st.markdown(f"""
<div class="bp-topbar">
    <a href="?nav=home" target="_self"
       style="font-size:1.3rem; font-weight:700; letter-spacing:-.01em;
              text-decoration:none; color:inherit; cursor:pointer;">
        <span style="color:#FF3D47;">Miguel</span> for Coupa
    </a>
    <span style="font-size:11px; color:#aaa; margin-left:16px; margin-top:2px;">
        Supplier Data Management
    </span>
    <span style="flex:1;"></span>
    {_tb_logo}
</div>
""", unsafe_allow_html=True)

# ═════════════════════════════════════════════════════════════
# CUSTOM NAV — icône + label dans le même <a>
# ═════════════════════════════════════════════════════════════
def _cn(key): return "cn-item active" if page == {"cleansing":"Supplier Data Cleansing","migration":"Supplier Data Upload"}.get(key) else "cn-item"

_SVG_BROOM = """<svg width="22" height="22" viewBox="0 0 122.88 121.1" xmlns="http://www.w3.org/2000/svg" fill="currentColor"><path fill-rule="evenodd" clip-rule="evenodd" d="M62.89,56.03c1.11-0.35,2.34-0.25,3.72,0.37l10.4,7.87c2.26,1.71,4.24,3.78,2.73,6.9c-0.51,1.06-1.4,2.1-2.38,3.49l-0.53,0.75c-1.97,2.8-2.61,2-5.71,1.83c0.56,13.37,1.75,27.82-2.64,40.88c-0.87,2.7-3.32,3.44-6.95,2.71l-6.1-2.03c4.11-6.14,6.16-13.85,6.44-22.89c-3.46,8.58-6.8,16.96-10.68,20.86l-6.28-2.08c0.61-3.05,1.05-5.43,0.35-6.9l-4.07,4.24l-9.33-5.77c6.36-3.36,11.62-7.87,15.6-13.73c-6.69,5.01-12.76,8.1-18.14,8.99c-2.75,0.83-4.49,0.35-5.16-1.53c-0.48-1.34-0.05-1.77,0.81-2.86c1.11-1.41,2.61-2.67,4.35-3.79c-3.13,1.1-4.64,0.95-6.37,1.51c-4.9,1.59-9.94-1.86-8.26-6.9c1.07-3.23,3.54-3.09,6.67-4.07l5.42-1.69c-5.19,0.28-10.32,0.45-15.02-0.25c-5.4-0.8-5.31-0.99-8.24-5.38c-3.94-5.91-6.25-11.45,2.52-9.16c16.73,3.18,33.56,5.34,51.25-0.98c-0.76-1.32-0.9-2.57-0.5-3.73C57.37,60.94,61.13,56.58,62.89,56.03L62.89,56.03z M113.8,2.42L74.45,51.53c-4.71,6.68,3.2,11.91,8.39,5.64l39.2-49.27C125.12,1.86,119.13-3.16,113.8,2.42L113.8,2.42z"/></svg>"""
_SVG_UPLOAD = """<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17,8 12,3 7,8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>"""
_SVG_GEAR   = """<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>"""
_SVG_MENU   = """<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg>"""

_nav_url = st.session_state.get("base_url") or "https://"
_nav_ok  = st.session_state.get("connected", False)
_nav_err = st.session_state.get("connect_error", "")
_nav_status_html = (
    f'<div class="cn-api-status" style="color:#2d8a4e;">&#10003; Connected</div>'
    if _nav_ok else
    (f'<div class="cn-api-status" style="color:#c0392b;font-size:10px;">{_nav_err}</div>' if _nav_err else
     '<div class="cn-api-status" style="color:#aaa;">Not connected</div>')
)

_api_url_val = st.session_state.get("base_url") or "https://"
_api_ok      = st.session_state.get("connected", False)
_api_status  = "✓ Connected" if _api_ok else ("Error: " + st.session_state.get("connect_error","") if st.session_state.get("connect_error") else "Not connected")
_api_s_color = "#2d8a4e" if _api_ok else ("#c0392b" if st.session_state.get("connect_error") else "#999")
_ac_c = "cn-item active" if page == "Supplier Data Cleansing" else "cn-item"
_ac_m = "cn-item active" if page == "Supplier Data Upload" else "cn-item"

st.markdown(f"""
<input type="checkbox" id="cn-toggle" class="cn-toggle">
<input type="checkbox" id="cn-api"    class="cn-api-toggle">
<nav class="cn-nav">
  <label for="cn-toggle" class="cn-btn">{_SVG_MENU}</label>
  <a href="?nav=cleansing" target="_self" class="{_ac_c}">
    <div class="cn-icon">{_SVG_BROOM}</div>
    <span class="cn-label">Supplier Data Cleansing</span>
  </a>
  <a href="?nav=migration" target="_self" class="{_ac_m}">
    <div class="cn-icon">{_SVG_UPLOAD}</div>
    <span class="cn-label">Supplier Data Upload</span>
  </a>
  <label for="cn-api" class="cn-gear">
    <div class="cn-icon">{_SVG_GEAR}</div>
    <span class="cn-label">API Connection</span>
  </label>
  <form class="cn-api-form" method="get" action="">
    <input type="hidden" name="api_connect" value="1">
    <input type="hidden" name="nav_page" value="{_py_nav_key}">
    <span class="cn-fl">Instance URL</span>
    <input type="text"     name="api_url" value="{_api_url_val}" placeholder="https://client.coupahost.com"
           onkeydown="event.stopPropagation()" onkeyup="event.stopPropagation()" onkeypress="event.stopPropagation()">
    <span class="cn-fl">Client ID</span>
    <input type="text"     name="api_cid" placeholder="Client ID..."
           onkeydown="event.stopPropagation()" onkeyup="event.stopPropagation()" onkeypress="event.stopPropagation()">
    <span class="cn-fl">Client Secret</span>
    <input type="password" name="api_sec" placeholder="••••••••"
           onkeydown="event.stopPropagation()" onkeyup="event.stopPropagation()" onkeypress="event.stopPropagation()">
    <button type="submit" class="cn-submit">Connect</button>
    <div class="cn-api-status" style="color:{_api_s_color};">{_api_status}</div>
  </form>
</nav>
""", unsafe_allow_html=True)

# ═════════════════════════════════════════════════════════════
# MAIN — dispatch par page
# ═════════════════════════════════════════════════════════════

# ─────────────────────────────────────────────────────────────
# PAGE : HOME
# ─────────────────────────────────────────────────────────────
if page == "Home":
    st.markdown(
        '<h2 style="text-align:center;margin-top:0;padding-top:0;">'
        'Welcome to <span style="color:#FF3D47;">Miguel</span></h2>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<p style="text-align:center;color:#555;font-size:14px;margin-bottom:24px;">'
        'BearingPoint\'s data management toolkit for Coupa - bulk operations on supplier data, '
        'quickly, safely, and without manual entry.</p>',
        unsafe_allow_html=True,
    )

    st.markdown("""
<div style="display:flex; gap:16px; align-items:stretch;">
  <div style="flex:1; border-radius:8px; padding:20px; background:rgba(255,61,71,0.04);">
    <h4 style="color:#1a1a1a;margin-top:0;">Supplier Data Cleansing</h4>
    <p style="color:#555;font-size:13px;line-height:1.6;">
      Identify and resolve data quality issues in your Coupa supplier repository.
      Detect duplicates, incomplete records, and inconsistent tax registrations.
    </p>
    <ul style="color:#555;font-size:13px;padding-left:18px;margin:8px 0 0;">
      <li>Duplicate detection</li>
      <li>Data quality scoring</li>
      <li>Automated remediation suggestions</li>
    </ul>
  </div>
  <div style="flex:1; border-radius:8px; padding:20px; background:rgba(255,61,71,0.04);">
    <h4 style="color:#1a1a1a;margin-top:0;">Supplier Data Upload</h4>
    <p style="color:#555;font-size:13px;line-height:1.6;">
      Bulk-upload supplier records in Coupa SIM from an Excel or CSV file.
      Supported fields: addresses, tax registrations (VAT / SIREN / SIRET),
      supplier name and display name.
    </p>
    <ul style="color:#555;font-size:13px;padding-left:18px;margin:8px 0 0;">
      <li>Column auto-detection</li>
      <li>Simulation mode before any live write</li>
      <li>Exportable results report</li>
    </ul>
  </div>
</div>""", unsafe_allow_html=True)

    st.markdown(unsafe_allow_html=True, body=_FOOTER_HTML)
    st.stop()


# ─────────────────────────────────────────────────────────────
# PAGE : SUPPLIER CLEANSING (early stop)
# ─────────────────────────────────────────────────────────────
if page == "Supplier Data Cleansing":
    st.markdown('<h2 style="text-align:center;margin-top:0;padding-top:0;">Supplier Data Cleansing</h2>', unsafe_allow_html=True)
    st.info("This module is under construction. It will be available in a future release.")
    st.markdown(unsafe_allow_html=True, body=_FOOTER_HTML)
    st.stop()




# ─────────────────────────────────────────────────────────────
# PAGE : SUPPLIER DATA UPLOAD
# ─────────────────────────────────────────────────────────────
st.markdown('<h2 style="text-align:center;margin-top:0;padding-top:0;">Supplier Data Upload</h2>', unsafe_allow_html=True)
tab1, tab2, tab3 = st.tabs(["File & Mapping", "Fields to Update", "Run"])


# ─────────────────────────────────────────────────────────────
# TAB 1 — FILE & MAPPING
# ─────────────────────────────────────────────────────────────
with tab1:
    st.write("Select a file containing the list of suppliers to update in Coupa SIM. "
             "The file must include a column with the **Coupa P2P ID** for each supplier.")

    uploaded = st.file_uploader(
        "Select your file (drag & drop accepted, Excel or CSV)",
        type=["xlsx", "xls", "csv"],
    )

    if uploaded:
        try:
            if uploaded.name.lower().endswith(".csv"):
                uploaded.seek(0)
                df = pd.read_csv(uploaded, sep=None, engine="python", encoding="utf-8-sig")
            else:
                df = pd.read_excel(uploaded)
            df = df.where(pd.notnull(df), None)
        except Exception as e:
            st.error(f"Could not read file: {e}")
            df = pd.DataFrame()

        st.session_state.df = df
        st.caption(f"{len(df)} rows · {len(df.columns)} columns · {uploaded.name}")

        with st.expander("Preview", expanded=True):
            st.dataframe(df.head(), use_container_width=True)

        st.subheader("Column Mapping")
        st.caption("Auto-detected, review and adjust if needed.")

        auto = auto_map(df)
        opts = [NONE_OPTION] + list(df.columns)

        def _sel(label, field, req=False):
            default = auto.get(field)
            idx = opts.index(default) if default in opts else 0
            return st.selectbox(f"{label}{' *' if req else ''}", opts,
                                index=idx, key=f"col_{field}")

        c1, c2, c3 = st.columns(3)

        with c1:
            st.markdown("**Identifier**")
            c_p2p    = _sel("P2P ID", "p2p_id", req=True)
            c_statut = _sel("Active", "active")
            st.caption('Accepted values: "Yes/No" or "True/False"')
            st.markdown("**Supplier name**")
            c_name  = _sel("Name", "name")
            c_dname = _sel("Display Name", "display_name")

        with c2:
            st.markdown("**Address**")
            c_street  = _sel("Street - Line 1", "street")
            c_city    = _sel("City", "city")
            c_postal  = _sel("Postal code", "postal")
            c_country = _sel("Country", "country")

        with c3:
            st.markdown("**Tax registrations**")
            c_tva   = _sel("VAT number", "tva")
            c_siren = _sel("SIREN", "siren")
            c_siret = _sel("SIRET", "siret")

        def _m(c): return None if c == NONE_OPTION else c
        st.session_state.col_mapping = {
            "p2p_id": _m(c_p2p), "active": _m(c_statut),
            "name": _m(c_name), "display_name": _m(c_dname),
            "street": _m(c_street), "city": _m(c_city), "postal": _m(c_postal),
            "country": _m(c_country), "tva": _m(c_tva),
            "siren": _m(c_siren), "siret": _m(c_siret),
        }

        if _m(c_p2p):
            st.success(f"P2P ID column identified: **{c_p2p}**")
        else:
            st.error("P2P ID column is required.")


# ─────────────────────────────────────────────────────────────
# TAB 2 — FIELDS TO UPDATE
# ─────────────────────────────────────────────────────────────
with tab2:
    st.write("Select the fields to update. Only checked items will be modified in Coupa.")
    st.divider()

    c1, c2 = st.columns(2)
    with c1:
        upd_addr = st.checkbox("Address  (street, city, postal code, country)", value=True)
        upd_tax  = st.checkbox("Tax registrations  (VAT / SIREN / SIRET)", value=True)
    with c2:
        upd_name  = st.checkbox("Name", value=False)
        upd_dname = st.checkbox("Display Name", value=False)

    st.session_state.update_flags = {
        "address": upd_addr, "tax_reg": upd_tax,
        "name": upd_name, "display_name": upd_dname,
    }

    if any([upd_addr, upd_tax, upd_name, upd_dname]):
        st.divider()
        if upd_addr:
            st.info("**Address**: updates the primary address on the SIM record. "
                    "Street Address 2 is cleared. SIM to P2P address sync is handled by Coupa.")
        if upd_tax:
            st.info("**Tax registrations**: existing active records deactivated in SIM and P2P, "
                    "then new records created: VAT (local=false), SIREN (local=true), SIRET (local=true).")
        if upd_name or upd_dname:
            st.info("**Name / Display Name**: changes the supplier label visible throughout Coupa. "
                    "Verify values in your file before running.")
    mapping = st.session_state.get("col_mapping", {})
    if mapping.get("active"):
        st.divider()
        st.info("**Supplier deactivation (Active column)**: if the Active column is mapped, "
                "any row with value *No* or *False* will set the P2P supplier status to **inactive** in Coupa. "
                "Rows with *Yes* or *True* are left unchanged.")


# ─────────────────────────────────────────────────────────────
# TAB 3 — RUN
# ─────────────────────────────────────────────────────────────
with tab3:
    dry_run    = st.toggle("Simulation mode (no writes to Coupa)", value=True)
    test_first = st.toggle("First row only", value=True)

    if dry_run:
        st.caption("No data will be written to Coupa, safe to test.")
    else:
        st.warning("Live mode — changes will be applied immediately to Coupa.")

    st.divider()

    issues = []
    if not st.session_state.connected:
        issues.append("Not connected, enter credentials in the settings panel.")
    if st.session_state.df is None:
        issues.append("No file loaded, go to File & Mapping.")
    elif not (st.session_state.col_mapping or {}).get("p2p_id"):
        issues.append("P2P ID column not mapped — go to File & Mapping.")

    for msg in issues:
        st.error(msg)

    go = st.button(
        "Run simulation" if dry_run else "Run update",
        type="primary",
        disabled=bool(issues),
    )

    if go:
        df_run = st.session_state.df.copy()
        if test_first:
            df_run = df_run.iloc[:1]
        mapping = st.session_state.col_mapping
        flags   = st.session_state.update_flags
        burl    = st.session_state.base_url
        token   = st.session_state.token
        n_total = len(df_run)

        st.caption(f"Processing {n_total} supplier{'s' if n_total > 1 else ''}"
                   + ("  ·  simulation" if dry_run else "") + "…")

        progress  = st.progress(0)
        status_ph = st.empty()
        table_ph  = st.empty()
        results   = []

        for i, (_, row) in enumerate(df_run.iterrows()):
            raw = row.get(mapping.get("p2p_id", ""), None)
            if raw is None or (isinstance(raw, float) and pd.isna(raw)):
                continue
            try:   p2p_id = str(int(float(str(raw))))
            except Exception: p2p_id = str(raw).strip()

            status_ph.caption(f"P2P {p2p_id} · {i+1} / {n_total}")
            try:
                ok, detail = process_one(burl, token, p2p_id, mapping, row, flags, dry_run)
            except Exception as exc:
                ok, detail = False, {"error": str(exc)}

            results.append({
                "P2P ID":   p2p_id,
                "SIM ID":   detail.get("sim_id",  "—"),
                "Supplier": detail.get("sim_name", "—"),
                "Status":   "OK" if ok else "Error",
                "Detail":   (" / ".join(detail.get("log", [])) if ok
                             else detail.get("error", "—")),
            })
            progress.progress((i + 1) / n_total)
            table_ph.dataframe(pd.DataFrame(results), use_container_width=True, hide_index=True)

        n_ok  = sum(1 for r in results if r["Status"] == "OK")
        n_err = len(results) - n_ok
        status_ph.markdown(
            f"**{n_ok} succeeded**" + (f" · ⚠️ {n_err} failed" if n_err else "")
            + ("  ·  simulation" if dry_run else "")
        )
        st.session_state.results = results

        if results:
            buf = io.BytesIO()
            pd.DataFrame(results).to_excel(buf, index=False)
            st.download_button(
                "Download results",
                data=buf.getvalue(),
                file_name=f"besync_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )

    if not go and st.session_state.results:
        st.subheader("Last run results")
        st.dataframe(pd.DataFrame(st.session_state.results),
                     use_container_width=True, hide_index=True)


# ═════════════════════════════════════════════════════════════
# FOOTER
# ═════════════════════════════════════════════════════════════
st.markdown(unsafe_allow_html=True, body=_FOOTER_HTML)
