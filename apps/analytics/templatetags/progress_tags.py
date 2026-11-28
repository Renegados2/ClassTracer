from django import template

from apps.engine.interpreter import Status

register = template.Library()
_LABELS = dict(Status.CHOICES)


@register.filter
def duration(ms):
    """12345 -> '12s', 95000 -> '1m 35s', 4000000 -> '1h 6m'."""
    try:
        seconds = int(ms or 0) // 1000
    except (TypeError, ValueError):
        return "–"
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


@register.filter
def result_label(value):
    return _LABELS.get(value, value or "–")
