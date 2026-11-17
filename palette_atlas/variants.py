"""Colour variants: several colourings of one atlas that share its swatch list.

The swatches on the atlas are always the live values of one variant, the
"stored" one. Switching writes the live values back into that variant and reads
the new variant's values into the swatches. Values are matched to swatches by a
stable id, so adding, removing or reordering swatches needs no bookkeeping here:
a swatch a variant has never seen simply keeps its current values.
"""

from types import SimpleNamespace

from . import atlas

# use_custom_ramp goes last: switching it on fills in gradient colours unless ramp_set is already true.
FIELDS = (
    "color", "roughness", "metallic", "emission", "alpha", "shadow_color", "light_color", "ramp_set",
    "use_custom_ramp",
)

_busy = 0


def busy():
    """True while this module is changing the active variant itself."""
    return _busy > 0


class _Busy:
    def __enter__(self):
        global _busy
        _busy += 1

    def __exit__(self, *exc):
        global _busy
        _busy -= 1


def ensure_uids(settings):
    """Give every swatch its own id. New and duplicated swatches get a fresh one."""
    seen = set()
    for sw in settings.swatches:
        if sw.uid <= 0 or sw.uid in seen:
            sw.uid = settings.next_uid
            settings.next_uid += 1
        seen.add(sw.uid)


def copy_values(src, dst):
    for field in FIELDS:
        value = getattr(src, field)
        setattr(dst, field, value[:] if hasattr(value, "__len__") else value)


def store(settings, variant):
    """Write the live swatch values into a variant."""
    ensure_uids(settings)
    variant.values.clear()
    for sw in settings.swatches:
        entry = variant.values.add()
        entry.uid = sw.uid
        copy_values(sw, entry)
    variant.shadow = settings.shadow
    variant.light = settings.light


def load(settings, variant):
    """Read a variant's values into the live swatches. The caller rebuilds the images."""
    ensure_uids(settings)
    entries = {entry.uid: entry for entry in variant.values}
    with atlas.suspend_updates():
        settings.shadow = variant.shadow
        settings.light = variant.light
        for sw in settings.swatches:
            entry = entries.get(sw.uid)
            if entry is not None:
                copy_values(entry, sw)


def sync(settings):
    """Bring the stored variant up to date with the live swatches, before saving or exporting."""
    if 0 <= settings.stored_variant < len(settings.variants):
        store(settings, settings.variants[settings.stored_variant])


def switch(mat):
    """Make the variant at active_variant the live one."""
    settings = mat.palette_atlas
    count = len(settings.variants)
    if not count:
        return
    target = min(max(settings.active_variant, 0), count - 1)
    with _Busy():
        if settings.active_variant != target:
            settings.active_variant = target
        if target == settings.stored_variant:
            return
        sync(settings)
        load(settings, settings.variants[target])
        settings.stored_variant = target
    atlas.rebuild(mat)


def unique_name(settings, name):
    names = {variant.name for variant in settings.variants}
    if name not in names:
        return name
    n = 2
    while f"{name} {n}" in names:
        n += 1
    return f"{name} {n}"


def add(mat, name):
    """Add a variant that starts as a copy of the current colours, and make it the live one.

    The first variant added also keeps the colours as they were, as "Original".
    """
    settings = mat.palette_atlas
    with _Busy():
        if not settings.variants:
            original = settings.variants.add()
            original.name = "Original"
            store(settings, original)
        else:
            sync(settings)
        variant = settings.variants.add()
        variant.name = unique_name(settings, name.strip() or "Variant")
        store(settings, variant)
        settings.stored_variant = len(settings.variants) - 1
        settings.active_variant = settings.stored_variant
    return variant


def remove(mat, index):
    """Remove a variant. Removing the live one shows its neighbour; removing the last keeps the colours."""
    settings = mat.palette_atlas
    count = len(settings.variants)
    if not 0 <= index < count:
        return
    with _Busy():
        if count == 1:
            settings.variants.clear()
            settings.stored_variant = settings.active_variant = 0
            return
        stored = settings.stored_variant
        if index == stored:
            stored = index - 1 if index > 0 else 1
            load(settings, settings.variants[stored])
        settings.variants.remove(index)
        if stored > index:
            stored -= 1
        settings.stored_variant = settings.active_variant = stored
    atlas.rebuild(mat)


def view(settings, index):
    """The atlas as it would be with a variant live, without changing anything.

    Returns something atlas.channel_maps can read: the settings themselves for the
    live variant, a stand-in for any other.
    """
    if index == settings.stored_variant or not 0 <= index < len(settings.variants):
        return settings
    variant = settings.variants[index]
    entries = {entry.uid: entry for entry in variant.values}
    return SimpleNamespace(
        grid=settings.grid,
        resolution=settings.resolution,
        margin=settings.margin,
        shadow=variant.shadow,
        light=variant.light,
        swatches=[entries.get(sw.uid, sw) for sw in settings.swatches],
    )
