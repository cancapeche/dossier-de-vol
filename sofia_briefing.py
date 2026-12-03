#!/usr/bin/env python3
"""
sofia_briefing.py — Assemble automatiquement un dossier de vol depuis les
services officiels français : SOFIA-Briefing (DGAC), aviation.meteo.fr
(Météo-France) et le SIA.

Premier et dernier code OACI = départ et arrivée. Tout code intermédiaire
n'est PAS un point survolé/tournant : c'est traité comme un **aérodrome de
déroutement/dégagement** (NOTAM + météo demandés pour ce terrain, trajet
NOTAM direct départ -> arrivée). Ex. : LFQO LFAK LFQQ = trajet LFQO -> LFQQ
avec LFAK en dégagement.

Ce fichier est le MOTEUR. L'interface graphique est dans app.py
(DossierDeVol.exe). Ce module reste utilisable seul en ligne de commande.

USAGE EN LIGNE DE COMMANDE (codes en arguments = pas d'invite) :
    python sofia_briefing.py LFQO LFQQ
    python sofia_briefing.py LFQO LFAK LFQQ --datetime 2026-09-10T15:00:00
    python sofia_briefing.py LFQO LFQQ --traffic VI --meteo-zones FRANCE EUROC
    python sofia_briefing.py LFQO LFQQ --no-merge --out-dir dossier/

Sans argument, une invite texte demande les codes OACI.

Le dossier fusionné est écrit dans --out-dir ET copié dans le dossier
Téléchargements (dossier_de_vol_<ROUTE>_<AAAAMMJJ_HHMM>.pdf). --no-downloads
pour désactiver, --downloads-dir pour choisir l'emplacement, --no-open pour
ne pas l'ouvrir automatiquement à la fin.

ÉTAT DES SECTIONS (vérifié en conditions réelles le 2026-09-10) :

  [OK] NOTAM trajet
      GET notamroute.html (session) -> POST postsaveinsessionprepa ->
      POST postNarrowRoutePibRequest (JSON NOTAM) ->
      POST /content/sofia/NarrowRoutePibPdf AVEC LE PAYLOAD COMPLET
      (selected[], adep, ades, title, validFrom, radius, corridor, ...).
      C'est ce POST qui génère le PDF ; le GET qui suit sert de repli.
      Le NullPointerException historique venait d'un POST tronqué
      (seulement :operation/uuid/isFromSofia) : le serveur ne trouvait
      alors rien en session pour le uuid -> NPE.
      Filtre règles de vol : `traffic` = "V" par défaut (VFR seul, comme
      la case VFR/IFR de SOFIA) -> le serveur ne renvoie que les NOTAM
      pertinents pour le VFR. --traffic VI pour VFR+IFR, --traffic I pour
      IFR seul.

  [OK] Météo trajet
      Même mécanique (prepa + postMeteoRoute), payload calqué sur un vrai
      clic navigateur (adep/ades/date/alt[]/width/zone/level/waypoints).
      Le JSON renvoyé sert surtout à récupérer la liste des aérodromes
      OPMET de la route. PDF via POST /content/sofia/MeteoRoutePdf.
      Les 503 "Unable to process weather request" observés auparavant
      étaient intermittents côté serveur ; on réessaie automatiquement.
      NB : ce PDF contient déjà OPMET + TEMSI/WINTEM FRANCE, il n'est donc
      PAS fusionné dans le dossier par défaut (doublon) — il est enregistré
      à part. --include-meteo-pdf pour l'inclure quand même.

  [OK] OPMET
      L'opération s'appelle `postOpmet` (et non `postOpmetRequest`). Elle
      exige des aérodromes qui possèdent réellement de l'OPMET : on prend
      la liste `opmet.aerodromes[].icao` du JSON météo trajet (le serveur
      renvoie `paramError` si on lui passe un terrain sans METAR, ex LFQO,
      ou si on ajoute un champ `date`). PDF via POST /content/sofia/OpmetPdf.

  [OK] TEMSI / WINTEM
      Opérations dédiées postTemsi / postWintem, une par zone
      (--meteo-zones, défaut FRANCE + EUROC pour un vol métropole). Chaque
      réponse liste des cartes avec un lien aviation.meteo.fr tout prêt,
      jeton `login=` inclus (généré par SOFIA) -> téléchargement direct des
      PDF. AUCUNE connexion Aeroweb nécessaire, aucun identifiant requis.
      Le helper aeroweb_login() (login MD5 côté client) est conservé pour
      référence ; AEROWEB_USER / AEROWEB_PASSWORD ne sont pas utilisées.
      Dédoublonnage sur (type, zone, échéance) : plus de cartes en double.

  [OK] VAC
      SOFIA (postgetlastlinkvacaerodrome) donne l'URL de l'Atlas VAC en
      vigueur, d'où on extrait le millésime AIRAC (eAIP_03_SEP_2026). La
      carte VAC d'un terrain est alors :
      https://www.sia.aviation-civile.gouv.fr/media/dvd/eAIP_<AIRAC>/
      Atlas-VAC/PDF_AIPparSSection/VAC/AD/AD-2.<OACI>.pdf
      (404 silencieux pour un terrain sans VAC publiée -> on l'ignore).

  [PARTIEL] SUP AIP
      Les pages SOFIA renvoient vers des listings SIA
      (documents/supaip/aip/id/6..10) ; chaque entrée est un PDF
      (documents/download/f/d/<id>/). Ce n'est pas filtré par route et
      chaque fichier pèse plusieurs Mo. Désactivé par défaut : --sup-aip
      pour récupérer l'index, --sup-aip-max N pour télécharger les N plus
      récents de la catégorie METROPOLE.

  [NON IMPLÉMENTÉ] AZBA
      https://www.sia.aviation-civile.gouv.fr/schedules est une appli JS
      dont l'API interne n'a pas été retrouvée sans navigateur piloté.
      La fonction lève NotImplementedError avec ce constat.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

# Imports directs (et non « à l'usage ») : un module manquant se voit tout de
# suite au lancement, et PyInstaller les embarque à coup sûr dans l'exe.
from PIL import Image
from pypdf import PdfReader, PdfWriter

# --------------------------------------------------------------------------
# Constantes
# --------------------------------------------------------------------------

BASE = "https://sofia-briefing.aviation-civile.gouv.fr"
API_URL = f"{BASE}/sofia"
CONTENT_URL = f"{BASE}/content/sofia"
NOTAM_PAGE = f"{BASE}/sofia/pages/notamroute.html"
METEO_PAGE = f"{BASE}/sofia/pages/meteoroute.html"

METEO_FR = "https://aviation.meteo.fr"
SIA_BASE = "https://www.sia.aviation-civile.gouv.fr"

HEADERS_COMMON = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:154.0) "
        "Gecko/20100101 Firefox/154.0"
    ),
    "Accept-Language": "fr,fr-FR;q=0.9,en-US;q=0.8,en;q=0.7",
}

HEADERS_XHR = {
    **HEADERS_COMMON,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": BASE,
    "Referer": NOTAM_PAGE,
}


class SofiaError(RuntimeError):
    pass


def _check(r: requests.Response, context: str) -> None:
    """raise_for_status() en gardant le corps de la réponse dans le message."""
    if 400 <= r.status_code < 600:
        raise SofiaError(
            f"{context}: HTTP {r.status_code} sur {r.url}\n"
            f"--- corps ({r.headers.get('Content-Type', '?')}) ---\n"
            f"{r.text[:1200]}"
        )


def _std_dt(dt_utc: datetime) -> str:
    """Format ISO utilisé par SOFIA (moment().utc().format()) : +00:00, pas Z."""
    return dt_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


# --------------------------------------------------------------------------
# Session + mécanique commune "sendData"
# --------------------------------------------------------------------------

def build_session() -> requests.Session:
    s = requests.Session()
    r = s.get(NOTAM_PAGE, headers=HEADERS_COMMON, timeout=30)
    r.raise_for_status()
    if not s.cookies.get("JSESSIONID"):
        raise SofiaError(
            "Aucun JSESSIONID reçu à l'ouverture de notamroute.html — "
            "SOFIA a peut-être changé son mécanisme de session."
        )
    return s


def _send_data(
    session: requests.Session,
    feature_op: str,
    fields: dict,
    href: str,
    dt_utc: datetime,
    type_vol: str,
    *,
    with_uuid: str | None,
    retries: int = 3,
) -> dict:
    """Rejoue la fonction JS sendData() : POST postsaveinsessionprepa puis
    POST <feature_op>, sur /sofia. Renvoie le JSON imbriqué décodé
    (status.message parsé)."""
    payload = dict(fields)
    payload["operation"] = feature_op
    payload["target"] = "#aside-target"
    payload["href"] = href
    payload["typeVol"] = type_vol
    payload["departure_date"] = dt_utc.strftime("%d-%m-%Y")
    payload["departure_time"] = dt_utc.strftime("%H%M")
    payload["lang"] = "fr"
    payload["routeVal"] = "false"
    if with_uuid:
        payload["uuid"] = with_uuid

    last: SofiaError | None = None
    for attempt in range(1, retries + 1):
        p1 = dict(payload)
        p1[":operation"] = "postsaveinsessionprepa"
        r1 = session.post(API_URL, headers=HEADERS_XHR, data=p1, timeout=45)
        _check(r1, f"POST postsaveinsessionprepa ({feature_op})")

        p2 = dict(payload)
        p2[":operation"] = feature_op
        r2 = session.post(API_URL, headers=HEADERS_XHR, data=p2, timeout=60)

        try:
            outer = r2.json()
        except ValueError:
            _check(r2, f"POST {feature_op}")
            raise SofiaError(f"POST {feature_op}: réponse non-JSON: {r2.text[:400]!r}")

        code = str(outer.get("status.code"))
        msg = outer.get("status.message") or ""
        if code == "200":
            if not msg.strip():
                return {}
            try:
                return json.loads(msg)
            except json.JSONDecodeError:
                return {"raw": msg}

        # 503 météo = souvent transitoire -> on réessaie
        last = SofiaError(f"POST {feature_op}: status.code={code} message={msg[:400]}")
        if code in ("503", "500") and attempt < retries:
            time.sleep(4 * attempt)
            continue
        break
    raise last or SofiaError(f"POST {feature_op}: échec après {retries} tentatives")


def _download_pdf(
    session: requests.Session,
    operation: str,
    post_data: dict,
    out_dir: Path,
    fallback_name: str,
    *,
    referer: str,
    retries: int = 4,
) -> Path:
    """POST /content/sofia/<operation> (génère + renvoie souvent le PDF),
    puis GET en repli. Enregistre le PDF, renvoie son chemin."""
    url = f"{CONTENT_URL}/{operation}"
    post_headers = {**HEADERS_XHR, "Referer": referer}
    get_headers = {
        **HEADERS_COMMON,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": referer,
    }
    get_params = {
        ":operation": operation,
        "uuid": post_data.get("uuid", ""),
        "isFromSofia": "true",
    }

    last: SofiaError | None = None
    for attempt in range(1, retries + 1):
        rp = session.post(url, headers=post_headers, data=post_data, timeout=90)
        if rp.status_code == 200 and "application/pdf" in rp.headers.get("Content-Type", ""):
            return _write_pdf(rp, out_dir, fallback_name)

        rg = session.get(url, headers=get_headers, params=get_params, timeout=90)
        if rg.status_code == 200 and "application/pdf" in rg.headers.get("Content-Type", ""):
            return _write_pdf(rg, out_dir, fallback_name)

        detail = _err_detail(rp) + " | GET: " + _err_detail(rg)
        last = SofiaError(f"{operation}: pas de PDF (tentative {attempt}/{retries}). {detail}")
        if attempt < retries:
            time.sleep(3 * attempt)
    raise last or SofiaError(f"{operation}: échec")


def _err_detail(r: requests.Response) -> str:
    ct = r.headers.get("Content-Type", "?")
    body = r.text[:600]
    m = re.search(r"resulted in an error in ([\w.]+).*?<pre>\s*(.*?)\s*</pre>", r.text, re.S)
    if m:
        body = f"{m.group(1)} :: {m.group(2)[:400]}"
    return f"POST/GET HTTP {r.status_code} ct={ct} {body!r}"


def _write_pdf(r: requests.Response, out_dir: Path, fallback_name: str) -> Path:
    cd = r.headers.get("Content-Disposition", "")
    name = None
    m = re.search(r'filename="?([^";]+)"?', cd) or re.search(r'name="([^"]+)"', r.headers.get("Content-Type", ""))
    if m:
        name = m.group(1).strip()
    out_path = out_dir / (name or fallback_name)
    out_path.write_bytes(r.content)
    return out_path


def _collect_notam_ids(inner: dict) -> list[str]:
    ids: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            if "id" in o and any(k in o for k in ("number", "nof", "series", "text", "traf")):
                ids.append(str(o["id"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(inner.get("listnotams", {}))
    # dédoublonne en gardant l'ordre
    seen = set()
    return [i for i in ids if not (i in seen or seen.add(i))]


# --------------------------------------------------------------------------
# 1. NOTAM trajet
# --------------------------------------------------------------------------

def fetch_notam(
    session: requests.Session, route: list[str], dt_utc: datetime, op_uuid: str,
    out_dir: Path, *, duration: int, radius: int, fl_lower: int, fl_upper: int,
    width: int, traffic: str, type_vol: str, **_ignored,
) -> tuple[dict, Path]:
    # Codes OACI entre départ et arrivée = aérodromes de déroutement/dégagement
    # (champ "alt[]" côté SOFIA), PAS des points tournants survolés : le
    # trajet NOTAM reste direct départ -> arrivée, et chaque aérodrome
    # intermédiaire est interrogé comme dégagement potentiel.
    alternates = route[1:-1]
    valid_from = _std_dt(dt_utc)
    calc_fields = {
        "valid_from": valid_from,
        "duration": str(duration),
        "traffic": traffic,
        "fl_lower": str(fl_lower),
        "fl_upper": str(fl_upper),
        "width": str(width),
        "radiusAD": str(radius),
        "route[]": [route[0], route[-1]],
        "alt[]": alternates,
        "isFromSofia": "true",
    }
    inner = _send_data(
        session, "postNarrowRoutePibRequest", calc_fields,
        "/sofia/pages/notamroute.html", dt_utc, type_vol, with_uuid=op_uuid,
    )
    if not inner:
        raise SofiaError("postNarrowRoutePibRequest: réponse vide (route/date ?).")

    ids = _collect_notam_ids(inner)
    pdf_post = {
        "selected[]": ids,
        "adep": route[0],
        "ades": route[-1],
        "alt[]": alternates,
        "waypoints[]": [],
        "radius": str(radius),
        "corridor": str(width),
        "fl_lower": str(fl_lower),
        "fl_upper": str(fl_upper),
        "title": "prepa_roadnotam",
        "duration": str(duration),
        "validFrom": valid_from,
        "uuid": op_uuid,
        "isFromSofia": "true",
        ":operation": "NarrowRoutePibPdf",
    }
    pdf = _download_pdf(
        session, "NarrowRoutePibPdf", pdf_post, out_dir, "notam_trajet.pdf",
        referer=NOTAM_PAGE,
    )
    return inner, pdf


def summarize_notams(inner: dict) -> str:
    lines = [
        f"  PIB UID  : {inner.get('pibUid')}",
        f"  Validité : {inner.get('validFrom')} -> {inner.get('validTo')}",
        f"  FL       : {inner.get('lowerFl')} - {inner.get('upperFl')}",
        f"  NOTAM    : {inner.get('nbNotams')}",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 2. Météo trajet  (+ renvoie opmet/temsi/wintem pour les sections 3 et 4)
# --------------------------------------------------------------------------

def fetch_meteo(
    session: requests.Session, route: list[str], dt_utc: datetime, op_uuid: str,
    out_dir: Path, *, meteo_level: int = 100, meteo_zone: str = "FRANCE",
    meteo_width: int = 45, type_vol: str = "N", **_ignored,
) -> tuple[dict, Path]:
    adep, ades = route[0], route[-1]
    alternates = route[1:-1]  # aérodromes de déroutement, pas des points survolés
    valid_from = _std_dt(dt_utc)
    calc_fields = {
        "adep": adep,
        "ades": ades,
        "date": valid_from,
        "alt[]": alternates,
        "width": str(meteo_width),
        "zone": meteo_zone,
        "level": str(meteo_level),
        "waypoints": "false",
        "isFromSofia": "true",
    }
    inner = _send_data(
        session, "postMeteoRoute", calc_fields,
        "/sofia/pages/meteoroute.html", dt_utc, type_vol, with_uuid=None,
    )
    if not inner or "opmet" not in inner:
        raise SofiaError(f"postMeteoRoute: réponse inattendue: {str(inner)[:400]}")

    pdf_post = {
        ":operation": "MeteoRoutePdf",
        "validFrom": valid_from,
        "uuid": op_uuid,
        "isFromSofia": "true",
        "isFlightRecord": "false",
    }
    pdf = _download_pdf(
        session, "MeteoRoutePdf", pdf_post, out_dir, "meteo_trajet.pdf",
        referer=METEO_PAGE,
    )
    return inner, pdf


# --------------------------------------------------------------------------
# 3. OPMET
# --------------------------------------------------------------------------

def fetch_opmet(
    session: requests.Session, meteo_inner: dict, dt_utc: datetime, op_uuid: str,
    out_dir: Path, *, type_vol: str = "N", **_ignored,
) -> Path:
    aerodromes = [a["icao"] for a in meteo_inner.get("opmet", {}).get("aerodromes", [])]
    if not aerodromes:
        raise SofiaError("Aucun aérodrome OPMET sur la route (rien à demander).")

    valid_from = _std_dt(dt_utc)
    inner = _send_data(
        session, "postOpmet", {"aerodromes[]": aerodromes, "isFromSofia": "true"},
        "/sofia/pages/meteoopmet.html", dt_utc, type_vol, with_uuid=None,
    )
    if not inner or "aerodromes" not in inner:
        raise SofiaError(f"postOpmet: réponse inattendue: {str(inner)[:400]}")

    pdf_post = {
        ":operation": "OpmetPdf",
        "validFrom": valid_from,
        "uuid": op_uuid,
        "isFromSofia": "true",
        "isFlightRecord": "false",
    }
    return _download_pdf(
        session, "OpmetPdf", pdf_post, out_dir, "opmet.pdf", referer=METEO_PAGE,
    )


# --------------------------------------------------------------------------
# 4. TEMSI / WINTEM  (opérations dédiées postTemsi / postWintem, par zone)
# --------------------------------------------------------------------------

# Zones acceptées par postTemsi/postWintem : FRANCE, EUROC (métropole),
# ANTILLES, GUYANE, ... Pour un vol métropole on prend FRANCE + EUROC.
DEFAULT_METEO_ZONES = ("FRANCE", "EUROC")


def _meteo_fr_download(session: requests.Session, link: str, out_path: Path) -> Path:
    """Télécharge une carte aviation.meteo.fr (jeton `login=` déjà dans le lien)."""
    url = link if link.startswith("http") else f"{METEO_FR}{link}"
    headers = {
        **HEADERS_COMMON,
        "Accept": "application/pdf,image/avif,image/webp,image/*,*/*;q=0.8",
        "Referer": f"{METEO_FR}/",
    }
    r = session.get(url, headers=headers, timeout=60)
    _check(r, f"GET {url}")
    ct = r.headers.get("Content-Type", "")
    if "pdf" not in ct and "image" not in ct:
        raise SofiaError(f"réponse non PDF/image (ct={ct}) {r.text[:200]!r}")
    if out_path.suffix == "":
        out_path = out_path.with_suffix(".pdf" if "pdf" in ct else ".png")
    out_path.write_bytes(r.content)
    return out_path


def fetch_temsi_wintem(
    session: requests.Session, dt_utc: datetime, zones: list[str], out_dir: Path,
    *, type_vol: str = "N", meteo_level: int = 100,
) -> list[tuple[str, Path | None, Exception | None]]:
    """Pour chaque zone : postTemsi + postWintem -> liens aviation.meteo.fr
    (jeton inclus) -> téléchargement des PDF. Renvoie une liste
    (nom, chemin|None, erreur|None). Dédoublonne sur (type, zone, échéance)."""
    meteo_sess = requests.Session()
    try:
        meteo_sess.get(f"{METEO_FR}/", headers=HEADERS_COMMON, timeout=20)
    except requests.RequestException:
        pass

    results: list[tuple[str, Path | None, Exception | None]] = []
    seen: set[str] = set()

    specs = [
        ("postTemsi", "temsi", "/sofia/pages/meteotemsi.html", {}),
        ("postWintem", "wintem", "/sofia/pages/meteowintem.html", {"level": str(meteo_level)}),
    ]
    for zone in zones:
        for feature, key, href, extra in specs:
            label = f"{key.upper()} {zone}"
            try:
                inner = _send_data(
                    session, feature, {"zone": zone, **extra}, href,
                    dt_utc, type_vol, with_uuid=None,
                )
            except SofiaError as e:
                results.append((label, None, e))
                continue
            items = [
                it
                for z in inner.get("zones", [])
                for it in (z.get(key) or [])
                if it.get("link")
            ]
            if not items:
                results.append((label, None, SofiaError("aucune carte publiée pour cette zone")))
                continue
            for it in items:
                tag = f"{it.get('type', key)}-{it.get('zone', zone)}-{it.get('deadline', '')}".replace(" ", "")
                if tag in seen:
                    continue
                seen.add(tag)
                try:
                    p = _meteo_fr_download(meteo_sess, it["link"], out_dir / tag)
                    results.append((tag, p, None))
                except (requests.RequestException, SofiaError) as e:
                    results.append((tag, None, e))
    return results


# --------------------------------------------------------------------------
# Aeroweb (aviation.meteo.fr) — connexion directe, repli pour TEMSI/WINTEM
# --------------------------------------------------------------------------

AEROWEB_LOGIN_URL = f"{METEO_FR}/login.php"
AEROWEB_LOGIN_AJAX = f"{METEO_FR}/ajax/login_valid.php"


def aeroweb_login(username: str, password: str) -> requests.Session:
    session = requests.Session()
    hg = {**HEADERS_COMMON, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
    r0 = session.get(AEROWEB_LOGIN_URL, headers=hg, timeout=20)
    _check(r0, "GET login.php")
    ha = {
        **HEADERS_COMMON,
        "Accept": "*/*",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": AEROWEB_LOGIN_URL,
        "Origin": METEO_FR,
    }
    r1 = session.post(
        AEROWEB_LOGIN_AJAX, headers=ha,
        data={"login": username, "password": hashlib.md5(password.encode()).hexdigest()},
        timeout=20,
    )
    _check(r1, "POST ajax/login_valid.php")
    if r1.text.strip() != "ok":
        raise SofiaError(f"Connexion Aeroweb refusée (réponse: {r1.text.strip()[:200]!r}).")
    return session


# --------------------------------------------------------------------------
# 5. VAC (SIA)  +  SUP AIP  +  AZBA
# --------------------------------------------------------------------------

def _current_airac_token(session: requests.Session) -> str:
    """Millésime eAIP en vigueur, via l'opération SOFIA de lien Atlas VAC."""
    r = session.post(
        API_URL, headers=HEADERS_XHR,
        data={":operation": "postgetlastlinkvacaerodrome"}, timeout=30,
    )
    _check(r, "POST postgetlastlinkvacaerodrome")
    url = (r.json() or {}).get("status.message", "")
    m = re.search(r"eAIP_([0-9]{2}_[A-Z]{3}_[0-9]{4})", url)
    if not m:
        raise SofiaError(f"Millésime eAIP introuvable dans: {url!r}")
    return m.group(1)


def fetch_vac(
    session: requests.Session, route: list[str], out_dir: Path,
) -> list[tuple[str, Path | None, Exception | None]]:
    token = _current_airac_token(session)
    tmpl = (
        f"{SIA_BASE}/media/dvd/eAIP_{token}/Atlas-VAC/"
        "PDF_AIPparSSection/VAC/AD/AD-2.{icao}.pdf"
    )
    headers = {**HEADERS_COMMON, "Accept": "application/pdf,*/*", "Referer": f"{SIA_BASE}/"}
    results: list[tuple[str, Path | None, Exception | None]] = []
    for icao in dict.fromkeys(route):  # unique, ordre conservé
        url = tmpl.format(icao=icao)
        try:
            r = requests.get(url, headers=headers, timeout=45)
            if r.status_code == 404:
                results.append((icao, None, SofiaError("pas de VAC publiée (404)")))
                continue
            _check(r, f"GET VAC {icao}")
            if "application/pdf" not in r.headers.get("Content-Type", ""):
                raise SofiaError(f"réponse non-PDF (ct={r.headers.get('Content-Type')})")
            out_path = out_dir / f"VAC_{icao}.pdf"
            out_path.write_bytes(r.content)
            results.append((icao, out_path, None))
        except (requests.RequestException, SofiaError) as e:
            results.append((icao, None, e))
    return results


SUP_AIP_LISTINGS = [f"{SIA_BASE}/documents/supaip/aip/id/{i}" for i in (6, 7, 8, 9, 10)]


def fetch_sup_aip(out_dir: Path, max_files: int) -> list[tuple[str, Path | None, Exception | None]]:
    headers = {**HEADERS_COMMON, "Accept": "text/html,*/*", "Referer": f"{SIA_BASE}/"}
    entries: list[tuple[str, str]] = []
    for listing in SUP_AIP_LISTINGS:
        try:
            r = requests.get(listing, headers=headers, timeout=30)
            r.raise_for_status()
        except requests.RequestException as e:
            entries.append((f"[listing échoué] {listing}: {e}", ""))
            continue
        for m in re.finditer(r'href="(https://[^"]+/documents/download/f/d/\d+/?)"', r.text):
            entries.append((m.group(1), m.group(1)))
    # dédoublonne
    seen = set()
    uniq = [(t, u) for t, u in entries if u and not (u in seen or seen.add(u))]

    (out_dir / "sup_aip_index.txt").write_text(
        "\n".join(u for _, u in uniq), encoding="utf-8"
    )
    results: list[tuple[str, Path | None, Exception | None]] = [
        ("index", out_dir / "sup_aip_index.txt", None)
    ]
    for i, (_, url) in enumerate(uniq[:max_files]):
        try:
            r = requests.get(url, headers={**headers, "Accept": "application/pdf,*/*"}, timeout=60)
            _check(r, f"GET SUP AIP {url}")
            name = f"SUP_AIP_{i:02d}.pdf"
            (out_dir / name).write_bytes(r.content)
            results.append((url, out_dir / name, None))
        except (requests.RequestException, SofiaError) as e:
            results.append((url, None, e))
    return results


def fetch_azba(*_a, **_kw):
    raise NotImplementedError(
        "AZBA non implémenté : https://www.sia.aviation-civile.gouv.fr/schedules "
        "est une application JavaScript dont l'API interne (liste des cartes AZBA "
        "horodatées) n'a pas pu être identifiée sans navigateur piloté. "
        "Les autres sections n'en dépendent pas."
    )


# --------------------------------------------------------------------------
# Assemblage
# --------------------------------------------------------------------------

def _downloads_dir() -> Path:
    """Dossier Téléchargements de l'utilisateur (gère le cas où il a été
    déplacé, via le registre Windows ; repli sur ~/Downloads)."""
    if sys.platform == "win32":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
            )
            val, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
            winreg.CloseKey(key)
            p = Path(os.path.expandvars(val))
            if p.is_dir():
                return p
        except OSError:
            pass
    return Path.home() / "Downloads"


def to_pdf(path: Path) -> Path:
    if path.suffix.lower() == ".pdf":
        return path
    pdf_path = path.with_suffix(".pdf")
    with Image.open(path) as im:
        im.convert("RGB").save(pdf_path, "PDF")
    return pdf_path


def merge_pdfs(pdf_paths: list[Path], out_path: Path) -> Path:
    writer = PdfWriter()
    for p in pdf_paths:
        try:
            reader = PdfReader(str(p))
            for page in reader.pages:
                writer.add_page(page)
        except Exception as e:  # un PDF corrompu ne doit pas tuer la fusion
            print(f"  (fusion) ignore {p.name}: {e}", file=sys.stderr)
    with open(out_path, "wb") as f:
        writer.write(f)
    return out_path


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("route", nargs="*",
                        help="Codes OACI : premier = départ, dernier = arrivée, "
                             "ceux du milieu = aérodromes de déroutement/dégagement "
                             "(ex: LFQO LFAK LFQQ). Si aucun n'est donné, le programme "
                             "les demande de façon interactive.")
    parser.add_argument("--datetime", dest="dt", default=None, help="Heure UTC ISO (défaut: maintenant)")
    parser.add_argument("--duration", type=int, default=1200)
    parser.add_argument("--radius", type=int, default=10)
    parser.add_argument("--fl-lower", type=int, default=0)
    parser.add_argument("--fl-upper", type=int, default=999)
    parser.add_argument("--width", type=int, default=5)
    parser.add_argument("--traffic", default="V",
                        help="Règles de vol pour le filtre NOTAM : V (VFR, défaut), "
                             "I (IFR) ou VI (les deux). SOFIA filtre les NOTAM selon ce choix.")
    parser.add_argument("--type-vol", dest="type_vol", default="N")
    parser.add_argument("--meteo-level", type=int, default=100)
    parser.add_argument("--meteo-zone", default="FRANCE",
                        help="Zone pour le calcul météo trajet (pas pour TEMSI/WINTEM)")
    parser.add_argument("--meteo-zones", nargs="+", default=list(DEFAULT_METEO_ZONES),
                        metavar="ZONE", help="Zones TEMSI/WINTEM (défaut: FRANCE EUROC)")
    parser.add_argument("--include-meteo-pdf", action="store_true",
                        help="Inclure le PDF 'Météo trajet' dans le dossier fusionné. "
                             "Par défaut il est seulement enregistré à part car il "
                             "reprend déjà OPMET + TEMSI/WINTEM FRANCE (doublon).")
    parser.add_argument("--out-dir", default=".")
    parser.add_argument("--downloads-dir", default=None,
                        help="Où copier le dossier final (défaut: dossier Téléchargements)")
    parser.add_argument("--no-downloads", action="store_true",
                        help="Ne pas copier le dossier final dans Téléchargements")
    parser.add_argument("--skip-notam", action="store_true")
    parser.add_argument("--skip-meteo", action="store_true")
    parser.add_argument("--skip-opmet", action="store_true")
    parser.add_argument("--skip-temsi", action="store_true")
    parser.add_argument("--skip-vac", action="store_true")
    parser.add_argument("--sup-aip", action="store_true", help="Récupérer l'index SUP AIP (SIA)")
    parser.add_argument("--sup-aip-max", type=int, default=0, help="Nb de SUP AIP à télécharger (0 = index seul)")
    parser.add_argument("--aeroweb-user", default=os.environ.get("AEROWEB_USER"),
                        help="(réservé — non utilisé : TEMSI/WINTEM passent par le jeton SOFIA)")
    parser.add_argument("--aeroweb-password", default=os.environ.get("AEROWEB_PASSWORD"),
                        help="(réservé — non utilisé)")
    parser.add_argument("--no-merge", action="store_true")
    parser.add_argument("--no-open", action="store_true", help="Ne pas ouvrir le PDF à la fin")
    parser.add_argument("--save-json", metavar="PATH", help="Sauver le JSON NOTAM brut")
    return parser


def default_args() -> argparse.Namespace:
    """Options par défaut (utilisé par l'interface graphique)."""
    return build_parser().parse_args([])


def main() -> int:
    args = build_parser().parse_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # console Windows lisible
        except (AttributeError, ValueError):
            pass

    if args.route:
        code, _ = run_briefing([c.upper() for c in args.route], args)
        return code
    return interactive_loop(args)


CODE_RE = re.compile(r"[A-Z0-9]{3,5}")


def _parse_codes(raw: str) -> list[str]:
    return CODE_RE.findall(raw.upper())


def interactive_loop(args) -> int:
    print("=" * 60)
    print("  DOSSIER DE VOL — SOFIA / Météo-France / SIA")
    print("=" * 60)
    print("Entrez les codes OACI : premier = départ, dernier = arrivée,")
    print("ceux du milieu = aérodromes de déroutement/dégagement (pas des points")
    print("survolés). Exemples :  LFQO LFQQ   |   LFPN LFAK LFOP")
    print("Laissez vide puis Entrée pour quitter.\n")

    last: Path | None = None
    while True:
        try:
            raw = input("Trajet > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not raw:
            break
        codes = _parse_codes(raw)
        if len(codes) < 2:
            print("  -> Il faut au moins 2 codes OACI (départ et arrivée). Réessayez.\n")
            continue

        import tempfile

        args.out_dir = tempfile.mkdtemp(prefix="sofia_")
        print(f"\nTrajet {' '.join(codes)} — récupération en cours...\n")
        try:
            _, deliverable = run_briefing(codes, args)
        except Exception as e:  # ne jamais fermer la fenêtre sur une exception
            print(f"\nERREUR inattendue : {e}\n")
            continue
        if deliverable:
            last = deliverable
            print(f"\n==> Dossier prêt : {deliverable}")
            if not args.no_open:
                try:
                    os.startfile(str(deliverable))  # type: ignore[attr-defined]
                except (AttributeError, OSError):
                    pass
        print("\n" + "-" * 60)
        print("Entrez un autre trajet, ou Entrée pour quitter.\n")

    if last:
        print(f"Dernier dossier : {last}")
    try:
        input("\nAppuyez sur Entrée pour fermer cette fenêtre...")
    except (EOFError, KeyboardInterrupt):
        pass
    return 0


def run_briefing(route: list[str], args) -> tuple[int, Path | None]:
    """Exécute toutes les sections pour une route, renvoie (code, PDF livré)."""
    dt_utc = (
        datetime.fromisoformat(args.dt).replace(tzinfo=timezone.utc)
        if args.dt else datetime.now(timezone.utc)
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    op_uuid = str(uuid.uuid4())

    kw = dict(
        duration=args.duration, radius=args.radius, fl_lower=args.fl_lower,
        fl_upper=args.fl_upper, width=args.width, traffic=args.traffic,
        type_vol=args.type_vol, meteo_level=args.meteo_level, meteo_zone=args.meteo_zone,
    )

    try:
        session = build_session()
    except (requests.RequestException, SofiaError) as e:
        print(f"Erreur de session: {e}", file=sys.stderr)
        return 1, None

    produced: list[Path] = []
    report: list[str] = []
    meteo_inner: dict | None = None

    # 1. NOTAM ------------------------------------------------------------
    if not args.skip_notam:
        try:
            notam_inner, notam_pdf = fetch_notam(session, route, dt_utc, op_uuid, out_dir, **kw)
            produced.append(notam_pdf)
            report.append(f"[OK]   NOTAM trajet   -> {notam_pdf.name}")
            print("NOTAM trajet: OK")
            print(summarize_notams(notam_inner))
            if args.save_json:
                Path(args.save_json).write_text(
                    json.dumps(notam_inner, ensure_ascii=False, indent=2), encoding="utf-8"
                )
        except (requests.RequestException, SofiaError) as e:
            report.append(f"[ECHEC] NOTAM trajet: {e}")
            print(f"NOTAM trajet: ECHEC — {e}", file=sys.stderr)
    else:
        report.append("[SKIP] NOTAM trajet")

    # 2. Météo ----------------------------------------------------------
    if not args.skip_meteo:
        try:
            meteo_inner, meteo_pdf = fetch_meteo(session, route, dt_utc, op_uuid, out_dir, **kw)
            if args.include_meteo_pdf:
                produced.append(meteo_pdf)
                report.append(f"[OK]   Météo trajet   -> {meteo_pdf.name} (dans le dossier)")
            else:
                report.append(f"[OK]   Météo trajet   -> {meteo_pdf.name} (à part, hors dossier — doublon OPMET/cartes)")
            print(f"Météo trajet: OK -> {meteo_pdf.name}")
        except (requests.RequestException, SofiaError) as e:
            report.append(f"[ECHEC] Météo trajet: {e}")
            print(f"Météo trajet: ECHEC — {e}", file=sys.stderr)
    else:
        report.append("[SKIP] Météo trajet")

    # 3. OPMET --------------------------------------------------------
    if not args.skip_opmet:
        if meteo_inner is None:
            report.append("[NON FAIT] OPMET: dépend de la météo trajet (échouée/ignorée)")
        else:
            try:
                opmet_pdf = fetch_opmet(session, meteo_inner, dt_utc, op_uuid, out_dir, type_vol=args.type_vol)
                produced.append(opmet_pdf)
                report.append(f"[OK]   OPMET          -> {opmet_pdf.name}")
                print(f"OPMET: OK -> {opmet_pdf.name}")
            except (requests.RequestException, SofiaError) as e:
                report.append(f"[ECHEC] OPMET: {e}")
                print(f"OPMET: ECHEC — {e}", file=sys.stderr)
    else:
        report.append("[SKIP] OPMET")

    # 4. TEMSI / WINTEM --------------------------------------------
    if not args.skip_temsi:
        try:
            tw = fetch_temsi_wintem(
                session, dt_utc, args.meteo_zones, out_dir,
                type_vol=args.type_vol, meteo_level=args.meteo_level,
            )
        except (requests.RequestException, SofiaError) as e:
            tw = []
            report.append(f"[ECHEC] TEMSI/WINTEM: {e}")
            print(f"TEMSI/WINTEM: ECHEC — {e}", file=sys.stderr)
        for name, path, err in tw:
            if path is not None:
                produced.append(to_pdf(path))
                report.append(f"[OK]   {name} -> {path.name}")
                print(f"{name}: OK -> {path.name}")
            else:
                report.append(f"[--]   {name}: {err}")
    else:
        report.append("[SKIP] TEMSI/WINTEM")

    # 5. VAC -----------------------------------------------------
    if not args.skip_vac:
        try:
            for icao, path, err in fetch_vac(session, route, out_dir):
                if path is not None:
                    produced.append(path)
                    report.append(f"[OK]   VAC {icao} -> {path.name}")
                    print(f"VAC {icao}: OK -> {path.name}")
                else:
                    report.append(f"[--]   VAC {icao}: {err}")
        except (requests.RequestException, SofiaError) as e:
            report.append(f"[ECHEC] VAC: {e}")
            print(f"VAC: ECHEC — {e}", file=sys.stderr)
    else:
        report.append("[SKIP] VAC")

    # SUP AIP (opt-in) ------------------------------------------------
    if args.sup_aip:
        try:
            for label, path, err in fetch_sup_aip(out_dir, args.sup_aip_max):
                if path is not None:
                    if path.suffix.lower() == ".pdf":
                        produced.append(path)
                    report.append(f"[OK]   SUP AIP {label} -> {path.name}")
                else:
                    report.append(f"[ECHEC] SUP AIP {label}: {err}")
        except Exception as e:
            report.append(f"[ECHEC] SUP AIP: {e}")

    # AZBA ---------------------------------------------------------
    try:
        fetch_azba()
    except NotImplementedError as e:
        report.append(f"[NON IMPLÉMENTÉ] AZBA: {e}")

    # Assemblage -------------------------------------------------------
    merged: Path | None = None
    if produced and not args.no_merge:
        merged = merge_pdfs(produced, out_dir / "dossier_de_vol.pdf")
        report.append(f"[OK]   Dossier fusionné -> {merged.name} ({len(produced)} pièces)")
        print(f"\nDossier de vol assemblé -> {merged}")

    # Copie dans le dossier Téléchargements --------------------------
    final = merged if merged else (produced[0] if len(produced) == 1 else None)
    deliverable = final
    if final and not args.no_downloads:
        dl_dir = Path(args.downloads_dir) if args.downloads_dir else _downloads_dir()
        try:
            dl_dir.mkdir(parents=True, exist_ok=True)
            stamp = dt_utc.strftime("%Y%m%d_%H%M")
            dest = dl_dir / f"dossier_de_vol_{'-'.join(route)}_{stamp}.pdf"
            dest.write_bytes(final.read_bytes())
            deliverable = dest
            report.append(f"[OK]   Copié dans Téléchargements -> {dest}")
            print(f"Copié dans Téléchargements -> {dest}")
        except OSError as e:
            report.append(f"[ECHEC] Copie Téléchargements: {e}")
            print(f"Copie Téléchargements: ECHEC — {e}", file=sys.stderr)

    print("\n--- Rapport ---")
    for line in report:
        print(line)

    return (0 if produced else 1), deliverable


if __name__ == "__main__":
    raise SystemExit(main())
