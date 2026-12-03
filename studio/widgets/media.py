from __future__ import annotations

from studio.scene import Region


def render_media(region: Region) -> str:
    cls = f"w-inner mode-{region.sizeMode}"
    if region.widget == "video":
        return f'''<div class="{cls} media-placeholder">
          <div class="media-icon">▶</div><div>Video</div>
        </div>'''

    if region.widget == "video_stream":
        return f'''<div class="{cls} media-placeholder stream-placeholder">
          <div class="media-live">LIVE</div><div>Video stream</div>
        </div>'''

    return f'''<div class="{cls} media-placeholder plugin-placeholder">
          <div class="media-icon">✦</div><div>Custom plugin</div>
        </div>'''
