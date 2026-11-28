"""Lightweight inline SVG reference example images sent by the agent to guide homeowners."""

from __future__ import annotations

from urllib.parse import quote

from app.models import ChatAttachment

_SVG_TEMPLATES: dict[str, tuple[str, str]] = {
    "meter_cabinet": (
        "Example: open meter cabinet with light on (don't touch inside)",
        """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
  <rect width="640" height="420" fill="#f1f5f9"/>
  <rect x="140" y="36" width="360" height="348" rx="14" fill="#ffffff" stroke="#334155" stroke-width="6"/>
  <rect x="172" y="72" width="136" height="120" rx="8" fill="#e2e8f0" stroke="#64748b" stroke-width="3"/>
  <text x="240" y="138" text-anchor="middle" font-family="sans-serif" font-size="16" font-weight="bold" fill="#0f172a">kWh Meter</text>
  <rect x="332" y="72" width="136" height="120" rx="8" fill="#ecfdf5" stroke="#059669" stroke-width="3"/>
  <text x="400" y="130" text-anchor="middle" font-family="sans-serif" font-size="15" font-weight="bold" fill="#065f46">Fuses / Breakers</text>
  <text x="400" y="152" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#047857">Turn light on</text>
  <rect x="172" y="216" width="296" height="132" rx="8" fill="#f8fafc" stroke="#94a3b8" stroke-dasharray="8 6" stroke-width="3"/>
  <text x="320" y="278" text-anchor="middle" font-family="sans-serif" font-size="15" font-weight="bold" fill="#334155">Open outer door only</text>
  <text x="320" y="302" text-anchor="middle" font-family="sans-serif" font-size="13" fill="#64748b">Keep whole cabinet inside frame</text>
</svg>""",
    ),
    "roof": (
        "Example: full roof slope photographed safely from ground level",
        """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
  <rect width="640" height="420" fill="#e0f2fe"/>
  <polygon points="80,240 320,80 560,240" fill="#9a3412" stroke="#431407" stroke-width="6"/>
  <rect x="130" y="240" width="380" height="140" fill="#f8fafc" stroke="#334155" stroke-width="5"/>
  <rect x="370" y="110" width="36" height="58" fill="#475569"/>
  <text x="320" y="210" text-anchor="middle" font-family="sans-serif" font-size="17" font-weight="bold" fill="#ffffff">Photo from garden or street</text>
  <text x="320" y="316" text-anchor="middle" font-family="sans-serif" font-size="15" fill="#334155">Include chimney, skylights &amp; full slope</text>
</svg>""",
    ),
    "heating": (
        "Example: current heating boiler and surrounding room",
        """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
  <rect width="640" height="420" fill="#f8fafc"/>
  <rect x="110" y="60" width="180" height="270" rx="12" fill="#e2e8f0" stroke="#334155" stroke-width="5"/>
  <text x="200" y="190" text-anchor="middle" font-family="sans-serif" font-size="16" font-weight="bold" fill="#0f172a">Boiler</text>
  <rect x="340" y="90" width="160" height="240" rx="40" fill="#dbeafe" stroke="#1d4ed8" stroke-width="5"/>
  <text x="420" y="205" text-anchor="middle" font-family="sans-serif" font-size="15" font-weight="bold" fill="#1e3a8a">Tank (if any)</text>
  <text x="320" y="378" text-anchor="middle" font-family="sans-serif" font-size="14" fill="#475569">Step back so boiler, tank &amp; wall space are visible</text>
</svg>""",
    ),
    "connection_box": (
        "Example: closed service connection box (HAK) with sticker visible",
        """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
  <rect width="640" height="420" fill="#f1f5f9"/>
  <rect x="190" y="60" width="260" height="250" rx="12" fill="#cbd5e1" stroke="#334155" stroke-width="5"/>
  <rect x="235" y="130" width="170" height="70" rx="6" fill="#fef3c7" stroke="#b45309" stroke-width="3"/>
  <text x="320" y="172" text-anchor="middle" font-family="sans-serif" font-size="18" font-weight="bold" fill="#78350f">3 x 35 A</text>
  <text x="320" y="362" text-anchor="middle" font-family="sans-serif" font-size="15" font-weight="bold" fill="#334155">Keep cover CLOSED — show rating sticker</text>
</svg>""",
    ),
}


def build_reference_attachment(kind: str | None) -> ChatAttachment | None:
    """Return a ChatAttachment with role='reference_example' for supported guided points."""
    if not kind or kind not in _SVG_TEMPLATES:
        return None
    caption, svg = _SVG_TEMPLATES[kind]
    data_url = "data:image/svg+xml;utf8," + quote(svg)
    return ChatAttachment(
        media_id=f"med_ref_{kind}",
        kind="image",
        url=data_url,
        thumbnail_url=data_url,
        mime_type="image/svg+xml",
        width=640,
        height=420,
        caption=caption,
        role="reference_example",
    )
