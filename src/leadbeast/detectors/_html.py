"""Shared HTML-parsing helpers for detectors (keeps detectors from calling each other).

Dev Spec §9: a detector may not call another detector — shared logic goes here.
"""

from __future__ import annotations

from dataclasses import dataclass

from selectolax.lexbor import LexborHTMLParser as HTMLParser


@dataclass
class ParsedPage:
    """Lightweight structured view over a fetched HTML page."""

    url: str
    status: int
    text: str
    html: str

    def tree(self) -> HTMLParser:
        return HTMLParser(self.html)


def extract_text(html: str, selector: str) -> str | None:
    tree = HTMLParser(html)
    node = tree.css_first(selector)
    return node.text(strip=True) if node else None


def extract_attr(html: str, selector: str, attr: str) -> str | None:
    tree = HTMLParser(html)
    node = tree.css_first(selector)
    return node.attributes.get(attr) if node else None


def has_text(html: str, needle: str) -> bool:
    return needle.lower() in html.lower()


def tag_count(html: str, selector: str) -> int:
    tree = HTMLParser(html)
    return len(tree.css(selector))


def meta_viewport_mobile_friendly(html: str) -> bool:
    """Rough mobile check — at minimum a <meta name="viewport"> is present."""
    return extract_attr(html, 'meta[name="viewport"]', "content") is not None


def detect_cms(html: str) -> str | None:
    """Best-effort CMS fingerprinting from HTML signals."""
    lowered = html.lower()
    patterns = {
        "wordpress": ["wp-content", "wp-includes", "wordpress"],
        "shopify": ["cdn.shopify.com", "shopify.theme"],
        "wix": ["static.wixstatic.com", "x-wix-"],
        "squarespace": ["static1.squarespace.com", "squarespace-cdn"],
        "webflow": ["webflow.com", "data-wf-"],
        "duda": ["dudamobile", "dudaone"],
        "godaddy": ["godaddy.com/websites", "websites.godaddy.com"],
    }
    for cms, markers in patterns.items():
        if any(m in lowered for m in markers):
            return cms
    return None


def detect_analytics(html: str) -> list[str]:
    """Analytics / tag manager / pixels present in the HTML."""
    found: list[str] = []
    lowered = html.lower()
    pairs = {
        "google_tag_manager": "googletagmanager.com/gtag",
        "google_analytics": "google-analytics.com/analytics.js",
        "ga4": "gtag.js",
        "meta_pixel": "connect.facebook.net",
        "plausible": "plausible.io/js",
        "matomo": "matomo.cloud",
        "hotjar": "static.hotjar.com",
    }
    for name, marker in pairs.items():
        if marker in lowered:
            found.append(name)
    return found


def detect_chatbot(html: str) -> list[str]:
    lowered = html.lower()
    pairs = {
        "intercom": "intercom.io",
        "drift": "drift.com",
        "tawk": "embed.tawk.to",
        "crisp": "client.crisp.chat",
        "hubspot_chat": "js.usemessages.com",
        "zendesk": "static.zdassets.com",
    }
    return [n for n, m in pairs.items() if m in lowered]


def detect_booking(html: str) -> list[str]:
    lowered = html.lower()
    pairs = {
        "calendly": "calendly.com",
        "acuity": "squarespacescheduling.com",
        "square_appt": "square.site",
        "setmore": "setmore.com",
        "square_booking": "booking.square.site",
    }
    return [n for n, m in pairs.items() if m in lowered]


def detect_newsletter(html: str) -> list[str]:
    lowered = html.lower()
    pairs = {
        "mailchimp": "mailchimp.com",
        "klaviyo": "klaviyo.com",
        "constant_contact": "constantcontact.com",
        "mailerlite": "mailerlite.com",
        "convertkit": "convertkit.com",
    }
    return [n for n, m in pairs.items() if m in lowered]


def detect_ecommerce(html: str) -> bool:
    lowered = html.lower()
    markers = ["add-to-cart", "add to cart", "/cart", "checkout", "shopify", "woocommerce"]
    return any(m in lowered for m in markers)


def contact_path_present(html: str) -> bool:
    """Does the page expose a click-to-call, booking button, or contact form?"""
    lowered = html.lower()
    return any(
        marker in lowered
        for marker in (
            "tel:",
            '<form',
            "mailto:",
            "book now",
            "get a quote",
            "contact us",
            "schedule",
        )
    )
