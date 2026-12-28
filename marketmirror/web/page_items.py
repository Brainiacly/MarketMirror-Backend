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
    'compare': [('image', 'Compare picture', False, True)],
    'signin': [('image', 'Sign-in picture', False, True)],
    'logo': [('image', 'Logo', False, True)],
}
PAGES = {'results': 'Results', 'home': 'Home', 'compare': 'Compare', 'signin': 'Admin sign-in', 'logo': 'Logo (every page)'}
# Built-in pictures are files that ship with the site; they are always the fallback and cannot be deleted (FR-ADM-11).
BUILT_IN = {'logo': ('Market Mirror logo (built-in)', 'assets/logo.svg'), 'home': ('Home picture (built-in)', 'assets/home-picture.webp'),
            'signin': ('House drawing (built-in)', 'drawn on the page')}
TYPES = {'image/png': b'\x89PNG\r\n\x1a\n', 'image/jpeg': b'\xff\xd8\xff', 'image/webp': b'RIFF', 'image/gif': b'GIF8'}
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
    """What every public page needs, per page: [{item, shown, image, alt}] in order, image being the custom picture's address or None."""
    alts = {r['image_id']: r['alt_text'] for r in repo.rows(select(site_images.c.image_id, site_images.c.alt_text))} if hasattr(repo, 'engine') else {}
    return {page: [{'item': x['item'], 'shown': x['shown'], 'image': f'/api/public/view?image={x["image_id"]}' if x['image_id'] else None,
                    'alt': alts.get(x['image_id'], '') if x['image_id'] else None} for x in load(repo, page)]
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
    known = {r['image_id'] for r in repo.rows(select(site_images.c.image_id).where(site_images.c.archived.is_(False)))}
    for item, ident in images.items():
        if item not in names or not names[item][2]:
            raise ValueError('Only a picture slot can have a picture.')
        if ident is not None and ident not in known:
            raise ValueError('That picture is archived or no longer stored. Restore it first, or choose another.')
    with repo.engine.begin() as c:
        c.execute(delete(layout_items).where(layout_items.c.page == page))
        c.execute(insert(layout_items), [dict(page=page, item=item, shown=item not in hidden or names[item][1], position=i,
                                              image_id=images.get(item) if names[item][2] else None) for i, item in enumerate(order)])


def reset(repo, page=None):
    with repo.engine.begin() as c:
        c.execute(delete(layout_items) if page is None else delete(layout_items).where(layout_items.c.page == page))


def images(repo, archived=None):
    """Custom pictures, newest first, each with where it is used ([page, ...]); archived=False or True picks one kind."""
    q = select(site_images.c.image_id, site_images.c.name, site_images.c.mime_type, site_images.c.width, site_images.c.height, site_images.c.alt_text,
               site_images.c.archived, site_images.c.uploaded_at, func.length(site_images.c.data).label('bytes')).order_by(site_images.c.image_id.desc())
    if archived is not None:
        q = q.where(site_images.c.archived.is_(bool(archived)))
    used = {}
    for r in repo.rows(select(layout_items.c.page, layout_items.c.image_id).where(layout_items.c.image_id.is_not(None))):
        used.setdefault(r['image_id'], []).append(PAGES.get(r['page'], r['page']))
    return [dict(r, used=used.get(r['image_id'], [])) for r in repo.rows(q)]


def clean_alt(alt):
    text = ' '.join(str(alt or '').split())
    if len(text) < 3:
        raise ValueError('Write alt text: a short description of the picture for people who cannot see it.')
    if len(text) > 250:
        raise ValueError('Keep the alt text to 250 characters or fewer.')
    return text


def upload(repo, name, data, username, alt=None):
    """Store one PNG, JPEG, WebP or GIF picture of up to 5 MB, with alt text, after checking what it really is. Returns its id."""
    alt_text = clean_alt(alt)
    if not data or len(data) > MAX_BYTES:
        raise ValueError('Choose a picture of up to 5 MB.')
    try:
        from PIL import Image
        with Image.open(BytesIO(data)) as picture:
            picture.verify()
        with Image.open(BytesIO(data)) as picture:
            kind = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp', 'GIF': 'image/gif'}.get(picture.format)
            width, height = picture.size
    except Exception:
        raise ValueError('That file is not a picture Market Mirror can show. Use PNG, JPEG, WebP or GIF.') from None
    if kind is None or not data.startswith(TYPES[kind]):
        raise ValueError('Use a PNG, JPEG, WebP or GIF picture.')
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
                                                    uploaded_at=now(), uploaded_by=by, alt_text=alt_text, archived=False)).inserted_primary_key[0]


def _in_use(c, ident):
    return c.execute(select(layout_items.c.page).where(layout_items.c.image_id == ident).limit(1)).first() is not None


def archive(repo, ident, on=True):
    """Archive an unused picture (it leaves the picture lists) or restore it. A picture a page uses cannot be archived."""
    with repo.engine.begin() as c:
        if on and _in_use(c, ident):
            raise ValueError('That picture is in use. Choose another picture for its page first.')
        return c.execute(update(site_images).where(site_images.c.image_id == ident).values(archived=bool(on))).rowcount


def remove(repo, ident):
    """Delete an unused custom picture. Built-in pictures are files, not stored here, so they cannot be deleted."""
    with repo.engine.begin() as c:
        if _in_use(c, ident):
            raise ValueError('That picture is in use. Choose another picture for its page first.')
        return c.execute(delete(site_images).where(site_images.c.image_id == ident)).rowcount


def picture(repo, ident):
    found = repo.rows(select(site_images.c.mime_type, site_images.c.data, site_images.c.sha256).where(site_images.c.image_id == ident))
    return found[0] if found else None


def set_picture(repo, page, image_id):
    """Choose the picture for one page's picture slot (None for the built-in picture, or no picture where there is none), keeping its other choices."""
    if page not in CATALOG:
        raise ValueError('Choose a listed page.')
    current = load(repo, page)
    slot = next((x['item'] for x in current if x['picture']), None)
    if slot is None:
        raise ValueError('That page has no picture.')
    images = {x['item']: x['image_id'] for x in current if x['picture']}
    images[slot] = image_id
    save(repo, page, [x['item'] for x in current], {x['item'] for x in current if not x['shown']}, images)


def set_shown(repo, page, shown):
    """Turn a page's optional parts on or off, keeping their order and pictures. Required parts always stay on."""
    current = load(repo, page)
    save(repo, page, [x['item'] for x in current], {x['item'] for x in current if not x['required'] and x['item'] not in shown},
         {x['item']: x['image_id'] for x in current if x['picture']})


def logo(repo):
    """The address of the custom logo, or None for the built-in one."""
    try:
        chosen = next((x['image_id'] for x in load(repo, 'logo') if x['picture']), None)
    except Exception:
        return None
    return f'/api/public/view?image={int(chosen)}' if chosen else None
