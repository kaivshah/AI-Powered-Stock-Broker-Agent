"""
app/services/notifications/email_templates.py
Jinja2 HTML email templates for signal alerts and daily digest.
"""
from __future__ import annotations
from typing import Any, Dict, List
from jinja2 import BaseLoader, Environment
from datetime import datetime

ACTION_COLORS = {
    "buy":    {"bg": "#D1FAE5", "border": "#059669", "text": "#065F46", "label": "BUY"},
    "sell":   {"bg": "#FEE2E2", "border": "#DC2626", "text": "#7F1D1D", "label": "SELL"},
    "reduce": {"bg": "#FEF3C7", "border": "#D97706", "text": "#78350F", "label": "REDUCE"},
    "hold":   {"bg": "#F3F4F6", "border": "#6B7280", "text": "#1F2937", "label": "HOLD"},
}

_ALERT_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#F9FAFB;font-family:-apple-system,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#F9FAFB;padding:24px 0;"><tr><td align="center">
<table width="560" cellpadding="0" cellspacing="0" style="background:#FFFFFF;border-radius:12px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,0.1);">
<tr><td style="background:#111827;padding:20px 28px;">
  <p style="margin:0;color:#9CA3AF;font-size:12px;text-transform:uppercase;">Stock Broker Agent</p>
  <p style="margin:4px 0 0;color:#FFFFFF;font-size:20px;font-weight:600;">Signal Alert</p>
</td></tr>
<tr><td style="padding:24px 28px 0;">
  <table cellpadding="0" cellspacing="0"><tr>
    <td style="background:{{ colors.bg }};border:1.5px solid {{ colors.border }};border-radius:8px;padding:6px 16px;">
      <span style="color:{{ colors.text }};font-size:15px;font-weight:700;">{{ colors.label }}</span>
    </td>
    <td style="padding-left:12px;">
      <span style="color:#111827;font-size:22px;font-weight:700;">{{ signal.ticker }}</span>
      {% if signal.company_name %}<span style="color:#6B7280;font-size:14px;margin-left:6px;">{{ signal.company_name }}</span>{% endif %}
    </td>
  </tr></table>
</td></tr>
<tr><td style="padding:16px 28px 0;">
  <table style="background:#F9FAFB;border-radius:8px;padding:14px 16px;width:100%;"><tr>
    <td><p style="margin:0;color:#6B7280;font-size:11px;text-transform:uppercase;">Signal Price</p>
        <p style="margin:2px 0 0;color:#111827;font-size:20px;font-weight:700;">${{ "%.2f"|format(signal.signal_price) }}</p></td>
    {% if signal.target_price %}<td align="center"><p style="margin:0;color:#6B7280;font-size:11px;text-transform:uppercase;">Target</p>
        <p style="margin:2px 0 0;color:#059669;font-size:16px;font-weight:600;">${{ "%.2f"|format(signal.target_price) }}</p></td>{% endif %}
    {% if signal.stop_loss %}<td align="right"><p style="margin:0;color:#6B7280;font-size:11px;text-transform:uppercase;">Stop Loss</p>
        <p style="margin:2px 0 0;color:#DC2626;font-size:16px;font-weight:600;">${{ "%.2f"|format(signal.stop_loss) }}</p></td>{% endif %}
  </tr></table>
</td></tr>
<tr><td style="padding:12px 28px 0;">
  <table width="100%"><tr>
    <td width="50%" style="padding-right:6px;"><div style="background:#EFF6FF;border-radius:8px;padding:12px 14px;">
      <p style="margin:0;color:#6B7280;font-size:11px;text-transform:uppercase;">Confidence</p>
      <p style="margin:4px 0 0;color:#1D4ED8;font-size:18px;font-weight:700;">{{ "%.0f"|format(signal.confidence_pct) }}%</p>
    </div></td>
    {% if signal.risk_reward_ratio %}<td width="50%" style="padding-left:6px;"><div style="background:#F5F3FF;border-radius:8px;padding:12px 14px;">
      <p style="margin:0;color:#6B7280;font-size:11px;text-transform:uppercase;">Risk / Reward</p>
      <p style="margin:4px 0 0;color:#6D28D9;font-size:18px;font-weight:700;">{{ "%.1f"|format(signal.risk_reward_ratio) }}x</p>
    </div></td>{% endif %}
  </tr></table>
</td></tr>
{% if signal.primary_reason %}<tr><td style="padding:16px 28px 0;">
  <div style="border-left:3px solid {{ colors.border }};padding-left:12px;">
    <p style="margin:0;color:#374151;font-size:14px;line-height:1.5;">{{ signal.primary_reason }}</p>
  </div>
</td></tr>{% endif %}
{% if signal.top_3_reasons %}<tr><td style="padding:16px 28px 0;">
  <p style="margin:0 0 8px;color:#111827;font-size:13px;font-weight:600;">Key Drivers</p>
  {% for r in signal.top_3_reasons %}
  <table cellpadding="0" cellspacing="0" style="margin-bottom:6px;width:100%;"><tr>
    <td width="20" style="vertical-align:top;padding-top:2px;">
      <span style="color:{{ '#059669' if r.bullish else '#DC2626' }};font-size:14px;">{{ '&#9650;' if r.bullish else '&#9660;' }}</span>
    </td>
    <td><span style="color:#374151;font-size:13px;">{{ r.reason }}</span>
        <span style="color:#9CA3AF;font-size:11px;margin-left:6px;">-- {{ r.source }}</span></td>
  </tr></table>
  {% endfor %}
</td></tr>{% endif %}
{% if signal.agent_scores %}<tr><td style="padding:16px 28px 0;">
  <p style="margin:0 0 8px;color:#111827;font-size:13px;font-weight:600;">Agent Consensus</p>
  <table width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #E5E7EB;border-radius:8px;overflow:hidden;">
    {% for ag in signal.agent_scores %}
    <tr style="border-bottom:1px solid #F3F4F6;">
      <td style="padding:8px 12px;color:#374151;font-size:12px;font-weight:500;text-transform:capitalize;">{{ ag.agent }}</td>
      <td style="padding:8px 12px;color:#6B7280;font-size:12px;text-transform:capitalize;">{{ ag.action.replace('_',' ') }}</td>
      <td style="padding:8px 12px;color:#374151;font-size:12px;font-weight:600;" align="right">{{ "%.0f"|format(ag.confidence_pct) }}%</td>
    </tr>
    {% endfor %}
  </table>
</td></tr>{% endif %}
{% if signal.counter_argument %}<tr><td style="padding:16px 28px 0;">
  <div style="background:#FFFBEB;border:1px solid #FDE68A;border-radius:8px;padding:12px 14px;">
    <p style="margin:0 0 4px;color:#92400E;font-size:11px;font-weight:600;text-transform:uppercase;">Bear Case</p>
    <p style="margin:0;color:#78350F;font-size:13px;line-height:1.5;">{{ signal.counter_argument[:300] }}{% if signal.counter_argument|length > 300 %}...{% endif %}</p>
  </div>
</td></tr>{% endif %}
{% if signal.risk_flags %}<tr><td style="padding:12px 28px 0;">
  {% for flag in signal.risk_flags %}<p style="margin:0 0 4px;color:#B45309;font-size:12px;">&#9888; {{ flag }}</p>{% endfor %}
</td></tr>{% endif %}
<tr><td style="padding:20px 28px;">
  <p style="margin:0 0 10px;color:#6B7280;font-size:12px;">Did you act on this signal?</p>
  <table cellpadding="0" cellspacing="0"><tr>
    <td style="padding-right:8px;">
      <a href="{{ feedback_base_url }}/signals/feedback-link?token={{ signal.traded_token }}"
         style="display:inline-block;background:#059669;color:#FFFFFF;text-decoration:none;font-size:13px;font-weight:600;padding:9px 20px;border-radius:7px;">&#10003; Traded</a>
    </td>
    <td>
      <a href="{{ feedback_base_url }}/signals/feedback-link?token={{ signal.skipped_token }}"
         style="display:inline-block;background:#F3F4F6;color:#374151;text-decoration:none;font-size:13px;font-weight:600;padding:9px 20px;border-radius:7px;border:1px solid #E5E7EB;">&#10005; Skipped</a>
    </td>
  </tr></table>
</td></tr>
<tr><td style="background:#F9FAFB;padding:14px 28px;border-top:1px solid #E5E7EB;">
  <p style="margin:0;color:#9CA3AF;font-size:11px;">Not financial advice. Generated {{ generated_at }} UTC. Expires in {{ expiry_hours }} hours.</p>
</td></tr>
</table></td></tr></table></body></html>"""

_DIGEST_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#F9FAFB;font-family:-apple-system,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#F9FAFB;padding:24px 0;"><tr><td align="center">
<table width="560" cellpadding="0" cellspacing="0" style="background:#FFFFFF;border-radius:12px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,0.1);">
<tr><td style="background:#111827;padding:20px 28px;">
  <p style="margin:0;color:#9CA3AF;font-size:12px;text-transform:uppercase;">Stock Broker Agent &middot; Daily Digest</p>
  <p style="margin:4px 0 0;color:#FFFFFF;font-size:20px;font-weight:600;">{{ date_str }}</p>
</td></tr>
<tr><td style="padding:20px 28px 0;">
  <table width="100%"><tr>
    <td align="center" style="background:#D1FAE5;border-radius:8px;padding:14px 8px;">
      <p style="margin:0;color:#065F46;font-size:22px;font-weight:700;">{{ stats.buy_count }}</p>
      <p style="margin:2px 0 0;color:#047857;font-size:11px;font-weight:600;text-transform:uppercase;">BUY</p></td>
    <td width="6"></td>
    <td align="center" style="background:#FEF3C7;border-radius:8px;padding:14px 8px;">
      <p style="margin:0;color:#78350F;font-size:22px;font-weight:700;">{{ stats.reduce_count }}</p>
      <p style="margin:2px 0 0;color:#B45309;font-size:11px;font-weight:600;text-transform:uppercase;">REDUCE</p></td>
    <td width="6"></td>
    <td align="center" style="background:#FEE2E2;border-radius:8px;padding:14px 8px;">
      <p style="margin:0;color:#7F1D1D;font-size:22px;font-weight:700;">{{ stats.sell_count }}</p>
      <p style="margin:2px 0 0;color:#B91C1C;font-size:11px;font-weight:600;text-transform:uppercase;">SELL</p></td>
    <td width="6"></td>
    <td align="center" style="background:#F3F4F6;border-radius:8px;padding:14px 8px;">
      <p style="margin:0;color:#1F2937;font-size:22px;font-weight:700;">{{ stats.hold_count }}</p>
      <p style="margin:2px 0 0;color:#6B7280;font-size:11px;font-weight:600;text-transform:uppercase;">HOLD</p></td>
  </tr></table>
</td></tr>
{% if signals %}<tr><td style="padding:20px 28px 0;">
  <p style="margin:0 0 10px;color:#111827;font-size:14px;font-weight:600;">Today's Signals</p>
  <table width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #E5E7EB;border-radius:8px;overflow:hidden;">
    <tr style="background:#F9FAFB;">
      <td style="padding:8px 12px;color:#6B7280;font-size:11px;font-weight:600;text-transform:uppercase;">Ticker</td>
      <td style="padding:8px 12px;color:#6B7280;font-size:11px;font-weight:600;text-transform:uppercase;">Action</td>
      <td style="padding:8px 12px;color:#6B7280;font-size:11px;font-weight:600;text-transform:uppercase;">Price</td>
      <td style="padding:8px 12px;color:#6B7280;font-size:11px;font-weight:600;text-transform:uppercase;">Conf.</td>
      <td style="padding:8px 12px;color:#6B7280;font-size:11px;font-weight:600;text-transform:uppercase;">Reason</td>
    </tr>
    {% for sig in signals %}{% set c = action_colors.get(sig.action, action_colors['hold']) %}
    <tr style="border-top:1px solid #F3F4F6;">
      <td style="padding:10px 12px;color:#111827;font-size:13px;font-weight:700;">{{ sig.ticker }}</td>
      <td style="padding:10px 12px;"><span style="background:{{ c.bg }};color:{{ c.text }};font-size:11px;font-weight:700;padding:3px 8px;border-radius:4px;">{{ c.label }}</span></td>
      <td style="padding:10px 12px;color:#374151;font-size:13px;">${{ "%.2f"|format(sig.signal_price) }}</td>
      <td style="padding:10px 12px;color:#374151;font-size:13px;font-weight:600;">{{ "%.0f"|format(sig.confidence_pct) }}%</td>
      <td style="padding:10px 12px;color:#6B7280;font-size:12px;">{{ (sig.primary_reason or '')[:60] }}{% if (sig.primary_reason or '')|length > 60 %}...{% endif %}</td>
    </tr>
    {% endfor %}
  </table>
</td></tr>
{% else %}<tr><td style="padding:20px 28px 0;">
  <div style="background:#F9FAFB;border-radius:8px;padding:20px;text-align:center;">
    <p style="margin:0;color:#6B7280;font-size:14px;">No signals today -- market conditions were neutral.</p>
  </div>
</td></tr>{% endif %}
<tr><td style="background:#F9FAFB;padding:16px 28px;border-top:1px solid #E5E7EB;margin-top:20px;">
  <p style="margin:0;color:#9CA3AF;font-size:11px;">Not financial advice. Signal accuracy varies with market conditions.</p>
</td></tr>
</table></td></tr></table></body></html>"""

_env = Environment(loader=BaseLoader())

def render_signal_alert(signal: Dict[str, Any], feedback_base_url: str, expiry_hours: int = 4) -> tuple[str, str]:
    action = signal.get("action", "hold")
    colors = ACTION_COLORS.get(action, ACTION_COLORS["hold"])
    generated_at = datetime.utcnow().strftime("%Y-%m-%d %H:%M")
    html = _env.from_string(_ALERT_HTML).render(
        signal=signal, colors=colors,
        feedback_base_url=feedback_base_url.rstrip("/"),
        generated_at=generated_at, expiry_hours=expiry_hours,
    )
    price = signal.get("signal_price", 0)
    reason = (signal.get("primary_reason") or "")[:60]
    subject = f"{colors['label']} {signal.get('ticker','')} @ ${price:.2f} -- {reason}"
    return subject, html

def render_daily_digest(signals: List[Dict[str, Any]], date_str: str) -> tuple[str, str]:
    stats = {
        "buy_count":    sum(1 for s in signals if s.get("action") == "buy"),
        "sell_count":   sum(1 for s in signals if s.get("action") == "sell"),
        "reduce_count": sum(1 for s in signals if s.get("action") == "reduce"),
        "hold_count":   sum(1 for s in signals if s.get("action") == "hold"),
    }
    html = _env.from_string(_DIGEST_HTML).render(
        signals=signals, stats=stats, date_str=date_str, action_colors=ACTION_COLORS,
    )
    total = len(signals)
    subject = f"Daily Digest -- {total} signal{'s' if total!=1 else ''} ({stats['buy_count']} BUY) · {date_str}"
    return subject, html