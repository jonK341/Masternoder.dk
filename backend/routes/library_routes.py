"""Knowledge Library pages and read-only JSON API.

/library/                 index with categories, featured, new, search (?q=) and filters (?category=, ?tag=)
/library/<slug>           article page
/api/library/articles     article metadata (supports ?q=, ?category=, ?tag=)
/api/library/categories   categories with article counts

Routes are registered on all_page_bp so they exist in both full and LITE_APP mode.
"""
import os
import re

from flask import jsonify, redirect, render_template, request

from backend.routes.all_page_routes import CONTENT_VERSION, all_page_bp
from backend.services import library_service as lib

_CACHE = 'public, max-age=300, stale-while-revalidate=60'


def _render(template, status=200, **ctx):
    resp = render_template(template, **ctx)
    return resp, status, {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': _CACHE,
                          'X-Content-Version': CONTENT_VERSION}


@all_page_bp.route('/library', methods=['GET'], strict_slashes=False)
def library_index():
    q = (request.args.get('q') or '').strip()[:100]
    category = (request.args.get('category') or '').strip()
    tag = (request.args.get('tag') or '').strip()[:60]
    if category and category not in lib.CATEGORY_IDS:
        category = ''
    articles = lib.load_articles()
    cats = lib.categories_with_counts()
    meta = [lib.public_meta(a) for a in articles]
    filtering = bool(q or category or tag)
    results = lib.search(q, category, tag) if filtering else []
    for c in cats:
        c['articles'] = [m for m in meta if m['category'] == c['id']]
    active_name = next((c['name'] for c in cats if c['id'] == category), '')
    from urllib.parse import quote
    return _render(
        'library/index.html',
        total=len(meta), q=q, q_enc=quote(q), category=category, tag=tag,
        categories=cats, results=results,
        featured=[m for m in meta if m['featured']],
        new_items=sorted([m for m in meta if m['new']], key=lambda m: (m['date'], m['title']), reverse=True)[:6],
        active_category_name=active_name,
    )


@all_page_bp.route('/library/index.html', methods=['GET'])
def library_index_html():
    return redirect('/library/', code=301)


@all_page_bp.route('/library/<slug>', methods=['GET'], strict_slashes=False)
def library_article(slug):
    slug_clean = slug[:-5] if slug.endswith('.html') else slug
    a = lib.get_article(slug_clean)
    if not a:
        sugg = lib.search(re.sub(r'[-_]+', ' ', slug_clean))[:5] or [lib.public_meta(x) for x in lib.load_articles()[:5]]
        return _render('library/not_found.html', 404, suggestions=sugg)
    if slug_clean != slug:
        return redirect(f'/library/{slug_clean}', code=301)
    body_html, toc = lib.render_markdown(a['body_md'])
    prev_article, next_article = lib.neighbours(a)
    return _render('library/article.html', a=lib.public_meta(a) | {'tags': a['tags'], 'sources': a['sources'],
                                                                  'related_links': a['related_links']},
                   body_html=body_html, toc=toc, related=lib.related_for(a),
                   prev_article=prev_article, next_article=next_article)


@all_page_bp.route('/api/library/articles', methods=['GET'])
def library_api_articles():
    q = (request.args.get('q') or '').strip()[:100]
    category = (request.args.get('category') or '').strip()
    tag = (request.args.get('tag') or '').strip()[:60]
    items = lib.search(q, category, tag)
    return jsonify({'success': True, 'count': len(items), 'articles': items})


@all_page_bp.route('/api/library/categories', methods=['GET'])
def library_api_categories():
    return jsonify({'success': True, 'categories': lib.categories_with_counts()})
