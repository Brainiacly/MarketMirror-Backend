# /marketmirror/web/page_items.py
"""Settings > Site layout: each public page's optional sections, graphs and picture, shown or hidden, in the administrator's order, and the
custom pictures uploaded for them. The original pictures stay as files on the site and are always the fallback: a slot with no custom
picture, or whose custom picture is removed, shows the original. Required parts (both paths, their yearly values and the charts of their
growth on Results) are always shown."""
import hashlib
from io import BytesIO
from sqlalchemy import select, insert, delete, update, func
from marketmirror.database.design import layout_items, site_images, admins

# page -> [(item, name, required, picture slot)] in the default order.
CATALOG = {
    'results': [('picture', 'Monthly breakdown picture', False, False), ('compare', 'Compare two runs', False, False),
                ('saved', 'Saved runs', False, False), ('plain', 'In plain words', False, False),
                ('graphs', 'Both paths by year: graphs and yearly table', True, False)],
    'home': [('points', 'Real data, no sign-up and Help cards', False, False), ('about', 'About Market Mirror', False, False),
             ('image', 'Home picture', False, True)],
}
PAGES = {'results': 'Results', 'home': 'Home'}
TYPES = {'image/png': b'\x89PNG\r\n\x1a\n', 'image/jpeg': b'\xff\xd8\xff', 'image/webp': b'RIFF'}
MAX_BYTES = 5 * 1024 * 1024


def _names(page):
    return {item: (name, required, slot) for item, name, required, slot in CATALOG[page]}


def load(repo, page):
    """[{item, name, shown, position, required, picture, image_id}] in display order; items never saved keep their default place."""
    names = _names(page)
    saved = {r['item']: r for r in repo.rows(select(layout_items).where(layout_items.c.page == page))} if hasattr(repo, 'engine') else {}
    out = []
    for i, (item, name, required, slot) in enumerate(CATALOG[page]):
        r = saved.get(item)
        out.append({'item': item, 'name': name, 'required': required, 'picture': slot, 'shown': True if required else (r['shown'] if r else True),
                    'position': r['position'] if r else 100 + i, 'image_id': r['image_id'] if r and slot else None})
    return sorted(out, key=lambda x: x['position'])


def public(repo):
    """What every public page needs, per page: [{item, shown, image}] in order, image being the custom picture's address or None."""
    return {page: [{'item': x['item'], 'shown': x['shown'], 'image': f'/api/public/view?image={x["image_id"]}' if x['image_id'] else None} for x in load(repo, page)]
            for page in CATALOG}


def save(repo, page, order, hidden, images):
    """order: item names, first to last; hidden: items to hide; images: {item: image id or None}. Raises ValueError with a plain message."""
    if page not in CATALOG:
        raise ValueError('Choose a listed page.')
    names = _names(page)
    if sorted(order) != sorted(names):
        raise ValueError('The list of sections could not be read. Reload the page and try again.')
    blocked = [names[i][0] for i in hidden if i in names and names[i][1]]
    if blocked:
        raise ValueError(', '.join(blocked) + ' is always shown: visitors need it to read their result.')
    known = {r['image_id'] for r in repo.rows(select(site_images.c.image_id))}
    for item, ident in images.items():
        if item not in names or not names[item][2]:
            raise ValueError('Only a picture slot can have a picture.')
        if ident is not None and ident not in known:
            raise ValueError('That picture is no longer stored. Reload the page and choose again.')
    with repo.engine.begin() as c:
        c.execute(delete(layout_items).where(layout_items.c.page == page))
        c.execute(insert(layout_items), [dict(page=page, item=item, shown=item not in hidden or names[item][1], position=i,
                                              image_id=images.get(item) if names[item][2] else None) for i, item in enumerate(order)])


def reset(repo, page=None):
    with repo.engine.begin() as c:
        c.execute(delete(layout_items) if page is None else delete(layout_items).where(layout_items.c.page == page))


def images(repo):
    return repo.rows(select(site_images.c.image_id, site_images.c.name, site_images.c.mime_type, site_images.c.width, site_images.c.height,
                            site_images.c.uploaded_at, func.length(site_images.c.data).label('bytes')).order_by(site_images.c.image_id.desc()))


def upload(repo, name, data, username):
    """Store one PNG, JPEG or WebP picture after checking what it really is and its size. Returns its id."""
    if not data or len(data) > MAX_BYTES:
        raise ValueError('Choose a picture of up to 5 MB.')
    try:
        from PIL import Image
        with Image.open(BytesIO(data)) as picture:
            picture.verify()
        with Image.open(BytesIO(data)) as picture:
            kind = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp'}.get(picture.format)
            width, height = picture.size
    except Exception:
        raise ValueError('That file is not a picture Market Mirror can show. Use PNG, JPEG or WebP.') from None
    if kind is None or not data.startswith(TYPES[kind]):
        raise ValueError('Use a PNG, JPEG or WebP picture.')
    if not (16 <= width <= 6000 and 16 <= height <= 6000):
        raise ValueError('The picture must be between 16 and 6,000 pixels on each side.')
    digest = hashlib.sha256(data).hexdigest()
    clean = ' '.join(str(name or 'Picture').split())[:100] or 'Picture'
    from marketmirror.database.repository import now
    with repo.engine.begin() as c:
        found = c.execute(select(site_images.c.image_id).where(site_images.c.sha256 == digest)).scalar_one_or_none()
        if found is not None:
            return found
        by = c.execute(select(admins.c.admin_id).where(admins.c.username == username)).scalar_one_or_none()
        return c.execute(insert(site_images).values(name=clean, mime_type=kind, width=width, height=height, data=data, sha256=digest,
                                                    uploaded_at=now(), uploaded_by=by)).inserted_primary_key[0]


def remove(repo, ident):
    """Delete a custom picture; every slot that used it goes back to the original picture."""
    with repo.engine.begin() as c:
        c.execute(update(layout_items).where(layout_items.c.image_id == ident).values(image_id=None))
        return c.execute(delete(site_images).where(site_images.c.image_id == ident)).rowcount


def picture(repo, ident):
    found = repo.rows(select(site_images.c.mime_type, site_images.c.data, site_images.c.sha256).where(site_images.c.image_id == ident))
    return found[0] if found else None
