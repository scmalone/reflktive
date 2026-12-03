"""The Console's settings-form schema, served by GET /widget-specs.

Only the attributes named here reach the client, so a field added to
`SettingField` or `WidgetSpec` later does not silently change the payload.
Template kinds (U18) add `template` and `origin`. The bundled sample-photo
catalog supplies the same labels and paths used by the renderer.
"""

from __future__ import annotations

from studio.widget_specs import WIDGET_SPECS
from studio.widget_templates import TEMPLATES
from studio.widgets.photo import PHOTOS


def widget_specs_payload() -> dict:
    widgets = []
    for spec in WIDGET_SPECS.values():
        template = TEMPLATES.get(spec.kind)
        extra = {"template": True, "origin": template.origin} if template else {"template": False}
        widgets.append({
            "kind": spec.kind,
            "label": spec.label,
            **extra,
            "settings": [
                {
                    "key": f.key,
                    "label": f.label,
                    "type": f.type,
                    "default": f.default,
                    "choices": list(f.choices),
                    "minimum": f.minimum,
                    "maximum": f.maximum,
                    "maxLength": f.max_length,
                }
                for f in spec.settings
            ],
        })
    return {"widgets": widgets, "photos": PHOTOS}
