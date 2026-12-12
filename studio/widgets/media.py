from __future__ import annotations

from studio.scene import Region


def render_media(region: Region) -> str:
    cls = f"w-inner mode-{region.sizeMode}"
    if region.widget == "video":
        return f'''<div class="{cls} media-placeholder">
          <div class="media-icon">▶</div><div>Video plays in Takeover mode</div>
        </div>'''

    if region.widget == "video_stream":
        return f'''<div class="{cls} media-placeholder stream-placeholder">
          <div>Live streaming is unavailable</div>
        </div>'''

    return f'''<div class="{cls} media-placeholder plugin-placeholder">
          <div class="media-icon">✦</div><div>Custom plugins are unavailable</div>
        </div>'''
