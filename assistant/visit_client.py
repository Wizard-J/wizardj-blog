"""Coarse visit metadata. The caller supplies the direct peer observed by Caddy."""
from ipaddress import IPv6Address, ip_address, ip_network
from pathlib import Path
import os

UNKNOWN = "无法识别"


def client_software(user_agent):
    ua = (user_agent or "").lower()[:4096]
    if not ua:
        return UNKNOWN, UNKNOWN, UNKNOWN
    if "ipad" in ua or "iphone" in ua or "ipod" in ua:
        system = "iPadOS" if "ipad" in ua else "iOS"
    elif "android" in ua:
        system = "Android"
    elif "windows" in ua:
        system = "Windows"
    elif "cros" in ua:
        system = "ChromeOS"
    elif "macintosh" in ua or "mac os x" in ua:
        system = "macOS"
    elif "linux" in ua:
        system = "Linux"
    else:
        system = UNKNOWN

    if "bot" in ua or "spider" in ua or "crawler" in ua:
        device = "爬虫"
    elif system == "iPadOS" or "tablet" in ua or (system == "Android" and "mobile" not in ua):
        device = "平板"
    elif system in {"iOS", "Android"} or "mobile" in ua:
        device = "手机"
    elif system in {"Windows", "macOS", "Linux", "ChromeOS"}:
        device = "电脑"
    else:
        device = UNKNOWN
    for label, tokens in (
        ("微信", ("micromessenger/",)), ("Edge", ("edg/", "edgios/", "edga/", "edge/")),
        ("Opera", ("opr/", "opios/")), ("三星浏览器", ("samsungbrowser/",)),
        ("Firefox", ("firefox/", "fxios/")), ("Chrome", ("chrome/", "crios/", "chromium/")),
        ("Safari", ("version/",)),
    ):
        if any(token in ua for token in tokens) and (label != "Safari" or "safari/" in ua):
            return device, system, label
    return device, system, UNKNOWN


def open_region_database():
    path = Path(os.environ.get("WIZARDJ_VISITS_GEO_DB", "/usr/local/share/GeoIP/dbip-city-lite.mmdb"))
    if path.is_file():
        import maxminddb
        return maxminddb.open_database(str(path))
    return None


def network_info(peer, reader):
    try:
        address = ip_address(peer)
    except ValueError:
        return UNKNOWN, UNKNOWN
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if not address.is_global or address.is_multicast or "%" in str(address):
        return UNKNOWN, "非公网地址"
    if address.version == 4:
        masked = str(address).rsplit(".", 1)[0] + ".*"
    else:
        masked = str(ip_network((address, 48), strict=False))
    if reader is None:
        return masked, UNKNOWN
    data = reader.get(str(address)) or {}
    places = [data.get("country", {})] + (data.get("subdivisions") or [])[:1]
    names = []
    for place in places:
        translations = place.get("names", {})
        name = translations.get("zh-CN") or translations.get("en") or place.get("iso_code")
        if name and name not in names:
            names.append(name)
    return masked, " · ".join(names) or UNKNOWN
