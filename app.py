"""Money bot: a private budget page. Your records live in data.json in your own private GitHub repository."""
import base64, hmac, json, shutil, tempfile, time
from pathlib import Path

import requests
import streamlit as st
import streamlit.components.v1 as components

API = "https://api.github.com"
KINDS = ("cycles", "entries", "settings")

st.set_page_config(page_title="Money bot", layout="wide", initial_sidebar_state="collapsed")


class Problem(Exception):
    """A fault with a message that is safe and useful to show."""


def secret(name):
    try:
        value = str(st.secrets[name]).strip()
    except Exception:
        value = ""
    if not value:
        raise Problem(f'Setup is not finished: add "{name}" under App settings, Secrets.')
    return value


# ---------- your records on GitHub ----------
def github(method, path, **kw):
    headers = {
        "Authorization": "Bearer " + secret("github_token"),
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        r = requests.request(method, f"{API}/repos/{secret('data_repo')}{path}", headers=headers, timeout=20, **kw)
    except requests.RequestException:
        raise Problem("GitHub could not be reached. Try again in a moment.") from None
    if r.status_code == 401:
        raise Problem("GitHub refused the token. It may have expired: make a new one and paste it into Secrets.")
    if r.status_code == 403:
        raise Problem("The token is not allowed to do this. Give it Contents: Read and write on the data repository.")
    if r.status_code == 404:
        raise Problem("The data repository or its data.json file was not found. Check data_repo in Secrets, and that the token covers that repository.")
    return r


def check_private():
    if not github("GET", "").json().get("private"):
        raise Problem("Your data repository is public, so anyone could read your records. Make it private on GitHub, then reload this page.")


def load():
    r = github("GET", "/contents/data.json")
    try:
        body = r.json()
        data = json.loads(base64.b64decode(body["content"]))
        return {k: dict(data.get(k) or {}) for k in KINDS}, body["sha"]
    except Exception:
        raise Problem("data.json could not be read. In the data repository, open its History to restore an earlier copy.") from None


def apply(data, ops):
    for o in ops:
        kind, _, key = str(o.get("path", "")).partition("/")
        if kind not in KINDS or not key:
            continue
        docs, act, new = data[kind], o.get("op"), o.get("data") or {}
        if act == "delete":
            docs.pop(key, None)
        elif act == "set":
            docs[key] = new
        elif act == "update" and key in docs:
            docs[key] = {**docs[key], **new}


def save(ops):
    """Apply the changes to the newest copy, so that phone and laptop do not overwrite each other."""
    for wait in (0, 0.5, 1, 2):
        time.sleep(wait)
        data, sha = load()
        before = json.dumps(data, sort_keys=True)
        apply(data, ops)
        if json.dumps(data, sort_keys=True) == before:
            return data
        text = json.dumps(data, ensure_ascii=False, indent=1)
        r = github("PUT", "/contents/data.json", json={
            "message": "Money bot update",
            "content": base64.b64encode(text.encode()).decode(),
            "sha": sha,
        })
        if r.ok:
            return data
        if r.status_code not in (409, 422) and r.status_code < 500:
            break
    raise Problem("GitHub did not accept the change.")


# ---------- password ----------
DARK = """<style>
.stApp,header[data-testid="stHeader"]{background:#0b0f0d!important;color:#e9f1ec!important;color-scheme:dark}
.stApp h1,.stApp label,.stApp label p{color:#e9f1ec!important}
[data-testid="stForm"]{border-color:#26332c!important}
.stApp [data-baseweb="input"],.stApp [data-baseweb="base-input"],.stApp [data-testid="stTextInputRootElement"]{background:#141c18!important;border-color:#3b5749!important}
.stApp input{color:#e9f1ec!important;-webkit-text-fill-color:#e9f1ec;background:#141c18!important}
.stApp [data-testid="stTextInput"] button{color:#e9f1ec!important;background:none!important}
[data-testid="stFormSubmitButton"] button{background:#63c795!important;border-color:#63c795!important}
[data-testid="stFormSubmitButton"] button *{color:#0b0f0d!important;font-weight:700}
[data-testid="stAlertContainer"]{background:#3a1c14!important}[data-testid="stAlertContainer"] *{color:#ffb39a!important}
</style>"""


@st.cache_resource
def attempts():
    return {"wrong": 0, "until": 0.0}


def door():
    if st.session_state.get("in"):
        return
    want = secret("password")
    if len(want) < 10:
        raise Problem("Choose a password of at least 10 characters in Secrets. This page is on the open web.")
    a = attempts()
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        st.title("Money bot")
        with st.form("door"):
            typed = st.text_input("Password", type="password", autocomplete="current-password")
            go = st.form_submit_button("Open", type="primary")
        if go:
            if time.time() < a["until"]:
                st.error("Too many wrong tries. Wait 15 minutes.")
            elif hmac.compare_digest(typed.encode(), want.encode()):
                a["wrong"] = 0
                st.session_state["in"] = True
                st.rerun()
            else:
                a["wrong"] += 1
                if a["wrong"] >= 5:
                    a.update(wrong=0, until=time.time() + 900)
                st.error("That password is not right.")
    st.stop()


# ---------- the page ----------
@st.cache_resource
def page_folder(stamp):
    folder = Path(tempfile.mkdtemp())
    shutil.copy(Path(__file__).with_name("money_page.html"), folder / "index.html")
    return str(folder)


page = components.declare_component(
    "money_bot", path=page_folder(Path(__file__).with_name("money_page.html").stat().st_mtime))

STYLE = """<style>
header[data-testid="stHeader"],footer{display:none}
.stMainBlockContainer,[data-testid="stMainBlockContainer"]{padding:0!important;max-width:none!important}
[data-testid="stVerticalBlock"]{gap:0!important}
.stApp,[data-testid="stMain"]{overflow:hidden!important}
iframe{display:block;height:100vh!important;height:100dvh!important}
</style>"""


def main():
    door()
    s = st.session_state
    if "data" not in s:
        check_private()
        s.data, _ = load()
        s.rev, s.done, s.error, s.seen = 1, [], "", None

    msg = s.get("page")  # what the page last sent: {n, ops, refresh}
    if isinstance(msg, dict) and msg.get("n") != s.seen:
        s.seen = msg.get("n")
        ops = [o for o in msg.get("ops") or [] if isinstance(o, dict) and o.get("id") not in s.done]
        try:
            if ops:
                s.data = save(ops)
                s.done = (s.done + [o.get("id") for o in ops])[-500:]
            elif msg.get("refresh"):
                s.data, _ = load()
            s.error = ""
        except Problem as e:
            s.error = str(e)
        s.rev += 1

    st.markdown(STYLE, unsafe_allow_html=True)
    page(data=s.data, rev=s.rev, done=s.done, error=s.error, key="page", default=None)


st.markdown(DARK, unsafe_allow_html=True)
try:
    main()
except Problem as e:
    st.error(str(e))
