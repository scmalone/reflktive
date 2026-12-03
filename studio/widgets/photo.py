from __future__ import annotations

from studio.scene import Region

PHOTOS = [
    {"file": "sample-photos/nature-mountain-lake.jpg", "label": "Mountain lake"},
    {"file": "sample-photos/nature-forest-path.jpg", "label": "Forest path"},
    {"file": "sample-photos/nature-sunset-beach.jpg", "label": "Coastal street"},
    {"file": "sample-photos/nature-sunset-coast.jpg", "label": "Sunset coast"},
    {"file": "sample-photos/nature-waterfall.jpg", "label": "Waterfall"},
    {"file": "sample-photos/pet-cat-grass.jpg", "label": "Cat in grass"},
    {"file": "sample-photos/pet-dog-road.jpg", "label": "Dog on road"},
    {"file": "sample-photos/pet-kitten.jpg", "label": "Kitten"},
    {"file": "sample-photos/pet-puppy.jpg", "label": "Puppy"},
]


def render_photo(region: Region) -> str:
    photo = PHOTOS[region.photoIndex] if region.photoIndex < len(PHOTOS) else PHOTOS[0]
    return f'''<div class="photo-frame" data-align-h="{region.alignH}" data-align-v="{region.alignV}">
      <img class="w-inner mode-{region.sizeMode}" src="{photo['file']}" alt="{photo['label']}">
    </div>'''
