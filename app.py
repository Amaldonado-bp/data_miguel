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
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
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

/* ── Bandeaux fixes : ne pas les estomper pendant un rerun ──
   Pendant qu'un script tourne, Streamlit passe ses elements en "stale" et
   leur applique une opacite reduite. Le bandeau de pied de page, rendu via
   st.markdown, se retrouve dans un de ces conteneurs et palit avec le reste.
   L'opacite d'un parent s'applique a tout son sous-arbre et ne peut pas etre
   annulee sur l'enfant : il faut donc neutraliser le CONTENEUR lui-meme,
   d'ou le :has(). Plusieurs selecteurs pour couvrir les variantes de DOM
   selon la version de Streamlit. */
[data-testid="stElementContainer"]:has(.bp-footer),
[data-testid="stMarkdown"]:has(.bp-footer),
[data-testid="stMarkdownContainer"]:has(.bp-footer),
.element-container:has(.bp-footer),
.stMarkdown:has(.bp-footer) {
    opacity: 1 !important;
    filter: none !important;
    transition: none !important;
}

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
    "token_exp": 0,          # epoch d'expiration du token OAuth Coupa
    "upload_name": "",
}.items():
    if k not in st.session_state:
        st.session_state[k] = v

# Duree d'inactivite au-dela de laquelle la session est fermee (secondes).
# La navigation entre onglets recharge la page : c'est le sessionStorage du
# navigateur, rafraichi a chaque action de l'utilisateur, qui porte la session.
IDLE_TIMEOUT = 5 * 60

# Fournisseurs traites en parallele depuis l'interface.
UI_WORKERS = 8

# ─────────────────────────────────────────────────────────────
# ESPACE DE TRAVAIL PERSISTANT
# Le formulaire de connexion et les onglets sont du HTML : les valider
# recharge la page, et Streamlit repart sur une session vierge. Le fichier
# televerse et le mapping de colonnes seraient donc perdus a chaque
# connexion ou changement d'onglet.
#
# On les conserve cote SERVEUR dans un cache partage entre sessions, indexe
# par un identifiant d'espace de travail (cid) qui, lui, voyage dans l'URL et
# le sessionStorage du navigateur. Purge automatique au bout d'une heure.
# ─────────────────────────────────────────────────────────────
WORKSPACE_TTL = 60 * 60


@st.cache_resource(show_spinner=False)
def _workspaces():
    return {}


def _workspace_prune(store):
    perimes = [k for k, v in store.items()
               if time.time() - v.get("ts", 0) > WORKSPACE_TTL]
    for k in perimes:
        store.pop(k, None)


def _workspace_save():
    """Sauve le travail en cours. Appele en fin de script."""
    cid = st.session_state.get("cid")
    if not cid or st.session_state.get("df") is None:
        return
    _workspaces()[cid] = {
        "df":            st.session_state.df,
        "col_mapping":   st.session_state.col_mapping,
        "update_flags":  st.session_state.update_flags,
        "results":       st.session_state.results,
        "upload_name":   st.session_state.get("upload_name", ""),
        "ts":            time.time(),
    }


def _clear_session(msg=""):
    st.session_state.token      = None
    st.session_state.token_exp  = 0
    st.session_state.connected  = False
    st.session_state.connect_error = msg

# Identifiant d'espace de travail : fourni par l'URL lors d'un rechargement,
# genere sinon. C'est la cle qui permet de retrouver le fichier et le mapping.
_qp_cid = st.query_params.get("cid", "")
if "cid" not in st.session_state:
    st.session_state.cid = _qp_cid or uuid.uuid4().hex
elif _qp_cid and _qp_cid != st.session_state.cid:
    st.session_state.cid = _qp_cid

_store = _workspaces()
_workspace_prune(_store)
_saved = _store.get(st.session_state.cid)
if _saved and st.session_state.df is None:
    st.session_state.df           = _saved.get("df")
    st.session_state.col_mapping  = _saved.get("col_mapping", {})
    st.session_state.update_flags = _saved.get("update_flags", {})
    st.session_state.results      = _saved.get("results", [])
    st.session_state.upload_name  = _saved.get("upload_name", "")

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
# SOCLE METIER
# La logique SIM/P2P vit dans sim_p2p_core.py, partagee avec
# bulk_update_sim.py et cleanup_p2p_duplicates.py. app.py ne porte plus que
# l'interface : aucun appel API n'est reimplemente ici.
#
# On importe UNIQUEMENT depuis sim_p2p_core, jamais depuis coupa_common du
# dossier parent : ce fichier est deploye sur Render depuis un depot dont la
# racine est ce dossier, le parent n'y existe pas.
# ─────────────────────────────────────────────────────────────
from sim_p2p_core import (                                            # noqa: E402
    SCOPES_SIM, as_text, make_session, process_supplier,
)
# ─────────────────────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────────────────────
NONE_OPTION      = "- not mapped -"

# ─────────────────────────────────────────────────────────────
# API HELPERS
# ─────────────────────────────────────────────────────────────
def _sv(row, col):
    """Valeur texte d'une cellule. as_text() retire les artefacts numeriques
    (708002100012.0, notation scientifique) : les numeros fiscaux et codes
    postaux doivent partir en TEXTE vers Coupa."""
    if not col or col not in row.index: return None
    v = row[col]
    if v is None or (isinstance(v, float) and pd.isna(v)): return None
    return as_text(v)

def api_get_token(base_url, client_id, secret):
    """Retourne (token, expiration_epoch, erreur)."""
    try:
        r = requests.post(f"{base_url}/oauth2/token", data={
            "client_id": client_id, "client_secret": secret,
            "grant_type": "client_credentials", "scope": SCOPES_SIM,
        }, verify=False, timeout=15)
        if r.status_code == 200:
            d = r.json()
            # On renouvelle 60 s avant l'expiration annoncee par Coupa, pour ne
            # jamais partir en appel API avec un token qui expire en vol.
            ttl = int(d.get("expires_in", 3600))
            return d.get("access_token"), time.time() + ttl - 60, None
        return None, 0, f"HTTP {r.status_code}: {r.text[:200]}"
    except Exception as e:
        return None, 0, str(e)

# Restore session from saved token (when Streamlit session resets after page navigation)
if st.query_params.get("api_restore") == "1":
    _rt = st.query_params.get("rt", "")
    _ru = st.query_params.get("ru", "").rstrip("/")
    _rn = st.query_params.get("rn", "")
    try:
        _re = float(st.query_params.get("re", "0"))
    except ValueError:
        _re = 0.0
    if _rt and _ru and (_re == 0 or _re > time.time()):
        st.session_state.token     = _rt
        st.session_state.base_url  = _ru
        st.session_state.token_exp = _re
        st.session_state.connected = True
        st.session_state.connect_error = ""
    elif _rt:
        _clear_session("Session expired, please reconnect.")
    if _rn and _rn in _NAV_MAP:
        st.session_state.page = _NAV_MAP[_rn]
    st.query_params.clear()

# Deconnexion demandee par le JS : inactivite depassee ou token expire.
if st.query_params.get("api_logout") == "1":
    _reason = st.query_params.get("why", "idle")
    _clear_session("Session expired after 5 minutes of inactivity."
                   if _reason == "idle" else "Session expired, please reconnect.")
    # Session fermee = espace de travail abandonne : on ne garde pas les
    # donnees fournisseurs d'un utilisateur parti.
    _workspaces().pop(st.session_state.get("cid", ""), None)
    st.session_state.df = None
    st.session_state.col_mapping = {}
    st.session_state.upload_name = ""
    _ln = st.query_params.get("ln", "")
    if _ln and _ln in _NAV_MAP:
        st.session_state.page = _NAV_MAP[_ln]
    st.query_params.clear()

# Token arrive a expiration pendant que la page etait ouverte.
if (st.session_state.get("connected") and st.session_state.get("token_exp")
        and st.session_state.token_exp <= time.time()):
    _clear_session("Session expired, please reconnect.")

# Handle API connection submitted from the nav form (placed here, after api_get_token is defined)
if st.query_params.get("api_connect") == "1":
    _nav_page = st.query_params.get("nav_page", "home")
    _aurl_raw = st.query_params.get("api_url", "").strip()
    _hostname = _aurl_raw.split("://")[-1].strip("/") if "://" in _aurl_raw else ""
    _aurl = _aurl_raw.rstrip("/") if _hostname else ""
    _acid = st.query_params.get("api_cid", "")
    _asec = st.query_params.get("api_sec", "")
    if _aurl and _acid and _asec:
        _tok, _exp, _err = api_get_token(_aurl, _acid, _asec)
        if _tok:
            st.session_state.token     = _tok
            st.session_state.base_url  = _aurl
            st.session_state.token_exp = _exp
            st.session_state.connected = True
            st.session_state.connect_error = ""
        else:
            _clear_session(_err or "Connection failed")
    else:
        st.session_state.connect_error = "Please enter a valid URL, Client ID and Secret."
    if _nav_page and _nav_page in _NAV_MAP:
        st.session_state.page = _NAV_MAP[_nav_page]
    st.query_params.clear()
    st.query_params["api_state"] = "1"

# ─────────────────────────────────────────────────────────────
_PAT = {
    "p2p_id":       [r'p2p.*id', r'coupa.*p2p', r'id.*p2p', r'p2p\b', r'coupa.*id', r'supplier.*id'],
    "name":         [r'^name$', r'^nom$', r'raison.{0,5}sociale'],
    "display_name": [r'display.{0,5}name', r'nom.{0,5}affich'],
    # "address line 2" doit passer AVANT "street" : sinon le motif adresse\b
    # revendique la colonne ligne 2 (l'attribution est exclusive).
    "street2":      [r'address.*line.*2', r'street.*(line.*)?2',
                     r'adresse.*(ligne.*)?2', r'complement.*adresse'],
    "street":       [r'adresse.{0,5}(n|rue|1)', r'^rue$', r'^street', r'adresse\b'],
    "city":         [r'^ville$', r'^city$'],
    "postal":       [r'code.{0,5}postal', r'postal.{0,5}code', r'\bcp\b', r'zip'],
    "address_country": [r'address.*country', r'pays.*adresse', r'adresse.*pays',
                        r'^pays$', r'^country$'],
    "tax_country":     [r'tax.*country', r'pays.*(tva|fiscal|taxe)',
                        r'(tva|fiscal|taxe).*pays'],
    "tva":          [r'\btva\b', r'\bvat\b'],
    "siren":        [r'\bsiren\b'],
    "siret":        [r'\bsiret\b'],
    "active":       [r'\bactive\b', r'\bactif\b', r'\bactiv\b'],
}


def auto_map(df):
    """{champ: colonne}. Attribution EXCLUSIVE : une colonne deja prise par un
    champ ne peut plus etre revendiquee par un autre. Sans cela une colonne
    "PAYS TVA" serait a la fois le pays des tax regs et le numero de TVA."""
    result, pris = {}, set()
    for field, pats in _PAT.items():
        found = None
        for pat in pats:
            for col in df.columns:
                if col not in pris and re.search(pat, str(col).lower()):
                    found = col; break
            if found: break
        if found: pris.add(found)
        result[field] = found
    return result

# ─────────────────────────────────────────────────────────────
# CORE PROCESSING
# ─────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────
# CORE PROCESSING
# Adaptateur : traduit (mapping, row) de l'UI en dict pour sim_p2p_core.
# ─────────────────────────────────────────────────────────────
_SESSION = make_session(UI_WORKERS)

def process_one(base_url, token, p2p_id, mapping, row, flags, dry_run):
    data = {champ: _sv(row, mapping.get(champ)) for champ in
            ("tva", "siren", "siret", "street", "city", "postal",
             "address_country", "tax_country", "name", "display_name")}
    data["active_raw"] = _sv(row, mapping.get("active"))
    # street2 : colonne non mappee -> None (on ne touche pas a la ligne 2) ;
    # mappee avec une cellule vide -> "" (on efface la ligne 2 dans Coupa).
    data["street2"] = ((_sv(row, mapping["street2"]) or "")
                       if mapping.get("street2") else None)
    return process_supplier(_SESSION, base_url, token, p2p_id, data, flags, dry_run)


# Page from session state (sidebar removed, nav custom handles navigation)
page = st.session_state.get("page", "Home")

# Intercept window-level events in capture phase so React never sees them
# for inputs inside the API form — the ONLY reliable way in Streamlit
_py_connected = str(st.session_state.get("connected", False)).lower()
_py_token     = st.session_state.get("token", "") or ""
_py_base_url  = st.session_state.get("base_url", "") or ""
_NAV_REVERSE  = {v: k for k, v in _NAV_MAP.items()}
_py_nav_key   = _NAV_REVERSE.get(page, "home")
_py_token_exp = float(st.session_state.get("token_exp") or 0)
_py_idle_ms   = IDLE_TIMEOUT * 1000
_py_cid       = st.session_state.get("cid", "")
_py_has_data  = "true" if st.session_state.get("df") is not None else "false"

st.iframe(f"""<script>
(function() {{
  var SS  = parent.sessionStorage;
  var KEY = '__bsync_api_';
  var pyConnected = {_py_connected};
  var pyToken     = "{_py_token}";
  var pyUrl       = "{_py_base_url}";
  var pyExp       = {_py_token_exp};      // expiration du token OAuth (epoch, s)
  var pyNavKey    = "{_py_nav_key}";
  var pyCid       = "{_py_cid}";          // identifiant d'espace de travail
  var pyHasData   = {_py_has_data};       // un fichier est-il charge cote serveur ?
  var IDLE_MS     = {_py_idle_ms};        // inactivite maximale

  // Le cid rattache la page a son espace de travail (fichier televerse +
  // mapping), conserve cote serveur. Python fait autorite des qu'il detient
  // reellement les donnees ; sinon on rejoue celui du navigateur.
  var cid = SS.getItem('__bsync_cid');
  if (pyHasData || !cid) {{ cid = pyCid; SS.setItem('__bsync_cid', cid); }}

  function now()   {{ return Date.now(); }}
  function wipe()  {{
    ['tok','url','nav','exp','last','cid'].forEach(function(k) {{ SS.removeItem('__bsync_' + k); }});
    SS.removeItem(KEY + 'api_sec');       // le secret ne survit pas a la session
  }}
  function touch() {{ SS.setItem('__bsync_last', String(now())); }}

  // La navigation entre onglets recharge la page : Streamlit repart sur une
  // session vierge. C'est le sessionStorage qui porte la connexion d'une page
  // a l'autre, et 'last' qui date la derniere action de l'utilisateur.
  if (pyConnected && pyToken) {{
    SS.setItem('__bsync_tok', pyToken);
    SS.setItem('__bsync_url', pyUrl);
    SS.setItem('__bsync_nav', pyNavKey);
    SS.setItem('__bsync_exp', String(pyExp));
    if (!SS.getItem('__bsync_last')) touch();
  }}

  if (!pyConnected && !parent.location.search.includes('api_restore')
                   && !parent.location.search.includes('api_logout')) {{
    var tok  = SS.getItem('__bsync_tok');
    var url  = SS.getItem('__bsync_url');
    var exp  = parseFloat(SS.getItem('__bsync_exp') || '0');
    var last = parseFloat(SS.getItem('__bsync_last') || '0');

    if (tok && url && url.length > 8) {{
      var idle    = last > 0 && (now() - last) > IDLE_MS;
      var expired = exp > 0 && (now() / 1000) >= exp;
      if (idle || expired) {{
        wipe();
        parent.location.href = '?api_logout=1&why=' + (idle ? 'idle' : 'token')
                             + '&ln=' + encodeURIComponent(pyNavKey);
      }} else {{
        // rn = la page DEMANDEE (deja resolue cote Python), pas la precedente :
        // sinon un clic sur un onglet renvoie sur celui d'ou l'on vient.
        touch();
        parent.location.href = '?api_restore=1&rn=' + encodeURIComponent(pyNavKey)
                             + '&rt=' + encodeURIComponent(tok)
                             + '&ru=' + encodeURIComponent(url)
                             + '&re=' + encodeURIComponent(String(exp))
                             + '&cid=' + encodeURIComponent(cid);
      }}
      return;
    }}
  }}

  // Pas encore connecte mais un espace de travail existe cote navigateur :
  // on recharge une fois avec ce cid pour recuperer fichier et mapping.
  // Cas typique : on televerse et on mappe AVANT de saisir les credentials.
  if (!pyConnected && !pyHasData && cid && cid !== pyCid) {{
    parent.location.href = '?nav=' + encodeURIComponent(pyNavKey)
                         + '&cid=' + encodeURIComponent(cid);
    return;
  }}

  if (!pyConnected && !pyToken) SS.removeItem('__bsync_tok');

  // --- Suivi d'activite + fermeture automatique apres inactivite ---
  if (pyConnected) {{
    var derniereEcriture = 0;
    function activite() {{
      // Ecriture throttlee a 5 s : inutile de toucher le storage a chaque pixel.
      if (now() - derniereEcriture > 5000) {{ derniereEcriture = now(); touch(); }}
    }}
    ['mousemove','mousedown','keydown','scroll','touchstart','click','input']
      .forEach(function(e) {{
        parent.window.addEventListener(e, activite, {{passive: true, capture: true}});
      }});
    touch();

    // Verification periodique : la page peut rester ouverte sans interaction.
    if (!parent.window.__bsyncIdleTimer) {{
      parent.window.__bsyncIdleTimer = parent.setInterval(function() {{
        var last = parseFloat(SS.getItem('__bsync_last') || '0');
        var exp  = parseFloat(SS.getItem('__bsync_exp')  || '0');
        var idle    = last > 0 && (now() - last) > IDLE_MS;
        var expired = exp > 0 && (now() / 1000) >= exp;
        if (idle || expired) {{
          parent.clearInterval(parent.window.__bsyncIdleTimer);
          parent.window.__bsyncIdleTimer = null;
          wipe();
          parent.location.href = '?api_logout=1&why=' + (idle ? 'idle' : 'token')
                               + '&ln=' + encodeURIComponent(pyNavKey);
        }}
      }}, 15000);
    }}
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
  <a href="?nav=cleansing&amp;cid={_py_cid}" target="_self" class="{_ac_c}">
    <div class="cn-icon">{_SVG_BROOM}</div>
    <span class="cn-label">Supplier Data Cleansing</span>
  </a>
  <a href="?nav=migration&amp;cid={_py_cid}" target="_self" class="{_ac_m}">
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
    <input type="hidden" name="cid" value="{_py_cid}">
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
                # dtype=str IMPERATIF : sans lui, une seule cellule vide fait
                # basculer la colonne en flottant et un SIRET 708002100012
                # arrive dans Coupa sous la forme "708002100012.0".
                df = pd.read_csv(uploaded, sep=None, engine="python",
                                 dtype=str, encoding="utf-8-sig")
            else:
                df = pd.read_excel(uploaded, dtype=str)
            df = df.where(pd.notnull(df), None)
        except Exception as e:
            st.error(f"Could not read file: {e}")
            df = pd.DataFrame()

        st.session_state.df = df
        st.session_state.upload_name = uploaded.name

    # Le fichier peut venir du widget (televersement) OU de l'espace de travail
    # restaure apres un rechargement de page (connexion API, changement
    # d'onglet). Dans les deux cas on affiche apercu et mapping.
    df = st.session_state.get("df")
    if df is not None:
        _fname = st.session_state.get("upload_name", "")
        st.caption(f"{len(df)} rows · {len(df.columns)} columns"
                   + (f" · {_fname}" if _fname else ""))
        if not uploaded:
            st.caption("↻ File and mapping restored from your previous step.")

        with st.expander("Preview", expanded=True):
            st.dataframe(df.head(), use_container_width=True)

        st.subheader("Column Mapping")
        st.caption("Auto-detected, review and adjust if needed.")

        auto  = auto_map(df)
        saved = st.session_state.get("col_mapping") or {}
        opts  = [NONE_OPTION] + list(df.columns)

        def _sel(label, field, req=False):
            # Un mapping deja valide par l'utilisateur prime sur l'auto-detection :
            # apres un rechargement de page, ses choix sont conserves.
            default = saved.get(field) or auto.get(field)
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
            c_street2 = _sel("Street - Line 2", "street2")
            c_city    = _sel("City", "city")
            c_postal  = _sel("Postal code", "postal")
            c_addr_country = _sel("Country", "address_country")
            st.caption("Enter the **ISO country code** (FR, DE, IT...). "
                       "Coupa only accepts ISO codes.")

        with c3:
            st.markdown("**Tax registrations**")
            c_tva   = _sel("VAT number", "tva")
            c_siren = _sel("SIREN", "siren")
            c_siret = _sel("SIRET", "siret")
            c_tax_country = _sel("Tax country", "tax_country")
            st.caption("Country of the tax registrations. Enter the **ISO country "
                       "code** (FR, DE, IT...). Defaults to FR if unmapped.")

        def _m(c): return None if c == NONE_OPTION else c
        st.session_state.col_mapping = {
            "p2p_id": _m(c_p2p), "active": _m(c_statut),
            "name": _m(c_name), "display_name": _m(c_dname),
            "street": _m(c_street), "street2": _m(c_street2),
            "city": _m(c_city), "postal": _m(c_postal),
            "address_country": _m(c_addr_country), "tax_country": _m(c_tax_country),
            "tva": _m(c_tva), "siren": _m(c_siren), "siret": _m(c_siret),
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

    _f = st.session_state.get("update_flags") or {}
    c1, c2 = st.columns(2)
    with c1:
        upd_addr = st.checkbox(
            "Address  (street line 1 & 2, city, postal code, address country)",
            value=_f.get("address", True))
        upd_tax  = st.checkbox("Tax registrations  (VAT / SIREN / SIRET)",
                               value=_f.get("tax_reg", True))
    with c2:
        upd_name   = st.checkbox("Name", value=_f.get("name", False))
        upd_dname  = st.checkbox("Display Name", value=_f.get("display_name", False))
        upd_status = st.checkbox("Status  (Active / Inactive)", value=_f.get("status", False))

    st.session_state.update_flags = {
        "address": upd_addr, "tax_reg": upd_tax,
        "name": upd_name, "display_name": upd_dname,
        "status": upd_status,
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

        # Chaque fournisseur coute une dizaine de secondes d'appels Coupa. En
        # serie, 25 fournisseurs prennent plusieurs minutes ; on les traite donc
        # en parallele. Les threads n'appellent QUE process_one : tout ce qui
        # touche a st.* reste dans le thread principal, via as_completed.
        a_traiter = []
        for i, (_, row) in enumerate(df_run.iterrows()):
            raw = row.get(mapping.get("p2p_id", ""), None)
            if raw is None or (isinstance(raw, float) and pd.isna(raw)):
                continue
            try:   p2p_id = str(int(float(str(raw))))
            except Exception: p2p_id = str(raw).strip()
            a_traiter.append((i, p2p_id, row))

        n_total = len(a_traiter) or 1
        lignes  = {}

        def _traiter(p2p_id, row):
            try:
                return process_one(burl, token, p2p_id, mapping, row, flags, dry_run)
            except Exception as exc:
                return False, {"error": str(exc)}

        with ThreadPoolExecutor(max_workers=UI_WORKERS) as pool:
            futures = {pool.submit(_traiter, pid, row): (i, pid)
                       for i, pid, row in a_traiter}
            fait = 0
            for fut in as_completed(futures):
                i, p2p_id = futures[fut]
                ok, detail = fut.result()
                lignes[i] = {
                    "P2P ID":   p2p_id,
                    "SIM ID":   detail.get("sim_id",  "—"),
                    "Supplier": detail.get("sim_name", "—"),
                    "Status":   "OK" if ok else "Error",
                    # process_supplier renvoie DEUX formes d'echec : une cle
                    # "error" (chaine) sur les sorties precoces, et une cle
                    # "errors" (liste) sur le chemin normal. Ne lire que
                    # "error" affichait "—" sur toute une famille d'echecs,
                    # alors que le message existait.
                    "Detail":   (" / ".join(detail.get("log", [])) if ok
                                 else (detail.get("error")
                                       or "; ".join(detail.get("errors", []))
                                       or " / ".join(detail.get("log", []))
                                       or "—")),
                }
                fait += 1
                status_ph.caption(f"{fait} / {n_total} processed")
                progress.progress(fait / n_total)
                # Le tableau suit l'ordre du fichier, pas l'ordre d'arrivee.
                results = [lignes[k] for k in sorted(lignes)]
                table_ph.dataframe(pd.DataFrame(results), use_container_width=True,
                                   hide_index=True)

        results = [lignes[k] for k in sorted(lignes)]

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


# Sauvegarde du travail en cours : survivra au prochain rechargement de page
# (connexion API, changement d'onglet).
_workspace_save()

# ═════════════════════════════════════════════════════════════
# FOOTER
# ═════════════════════════════════════════════════════════════
st.markdown(unsafe_allow_html=True, body=_FOOTER_HTML)
