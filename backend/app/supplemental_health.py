"""Recheck reviewed publisher images outside of reader requests."""

import hashlib
import json
import os
import tempfile
import time
from collections import Counter
from io import BytesIO
from pathlib import Path
from urllib.parse import urldefrag, urlsplit

from bs4 import BeautifulSoup
from PIL import Image, ImageOps

from .config import settings
from .extraction import ImportFailure, download
from .figure_candidates import decorative_element, original_asset_url, raster_candidates


HEALTHY_INTERVAL = 86400
RETRY_INTERVAL = 21600
RASTER = frozenset({'image/png', 'image/jpeg', 'image/webp'})
HTML = frozenset({'text/html', 'application/xhtml+xml'})


def _state_path(row):
    identity = [row.get(field) for field in ('id', 'source_url', 'preview_url', 'sha256', 'rgba_sha256', 'dimensions')]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return settings.data_dir / 'article-images' / 'supplemental-health' / (key + '.json')


def _state(row):
    try:
        result = json.loads(_state_path(row).read_text())
        return result if isinstance(result, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _save(row, state):
    path = _state_path(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as stream:
        try:
            json.dump(state, stream)
            stream.close()
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def current_link(row):
    state = _state(row)
    if state.get('blocked'):
        return {key: value for key, value in row.items() if key not in {'preview_url', 'preview_kind'}}
    return {**row, 'preview_url': state.get('preview_url', row['preview_url'])}


def _check(row, url, trusted_pixels):
    try:
        raw, _, final_url = download(url, origin=urlsplit(url).netloc, accepted_media=RASTER,
                                     timeout=5, max_bytes=8_000_000)
    except ImportFailure as error:
        if str(error) in {'来源返回 HTTP 403', '来源返回 HTTP 404', '来源返回 HTTP 410', '资源离开原文所在的 HTTPS 站点'}:
            return 'unavailable', str(error), None
        return 'retry', str(error), None
    try:
        with Image.open(BytesIO(raw), formats=('PNG', 'JPEG', 'WEBP')) as image:
            if (image.width * image.height > 20_000_000 or getattr(image, 'is_animated', False)
                    or sorted(image.size) != sorted(row['dimensions'])):
                return 'unavailable', '图片尺寸或帧数已改变', None
            oriented = ImageOps.exif_transpose(image)
            if list(oriented.size) == row['dimensions']:
                pixels = hashlib.sha256(oriented.convert('RGBA').tobytes()).hexdigest()
                if hashlib.sha256(raw).hexdigest() == row['sha256'] or pixels == trusted_pixels:
                    return 'healthy', final_url, pixels
        return 'unavailable', '图片内容已改变', None
    except (OSError, ValueError, Image.DecompressionBombError):
        return 'unavailable', '无法完整解码图片', None


def _declared_candidates(row, tried):
    page = urldefrag(row['source_url']).url
    try:
        raw, _, final = download(page, origin=urlsplit(page).netloc, accepted_media=HTML,
                                 timeout=5, max_bytes=3_000_000)
    except ImportFailure:
        return []
    soup = BeautifulSoup(raw, 'html.parser')
    candidates = {}
    host = urlsplit(row['preview_url']).netloc
    for image in (soup.select_one('article, main, [role="main"]') or soup).select('img'):
        if decorative_element(image) or image.find_parent(['nav', 'footer', 'header', 'aside']):
            continue
        for url in raster_candidates(image, final):
            parts = urlsplit(url)
            exact_original = original_asset_url(url) == original_asset_url(row['preview_url'])
            if parts.scheme == 'https' and (parts.netloc == host or exact_original) and url not in tried:
                candidates[url] = Path(parts.path).name
    filename = Path(urlsplit(row['preview_url']).path).name
    return sorted(candidates, key=lambda url: (original_asset_url(url) != original_asset_url(row['preview_url']), candidates[url] != filename))[:3]


def _refresh(row, previous, stamp):
    pixels = row.get('rgba_sha256') or previous.get('trusted_pixels')
    current = previous.get('preview_url', row['preview_url'])
    status, detail, verified = _check(row, current, pixels)
    if status != 'healthy':
        tried = {current}
        alternatives = [] if current == row['preview_url'] else [row['preview_url']]
        for candidate in (*alternatives, *_declared_candidates(row, tried | set(alternatives))):
            outcome, target, candidate_pixels = _check(row, candidate, pixels)
            if outcome == 'healthy':
                status, detail, verified = outcome, target, candidate_pixels
                break
    state = {**previous, 'id': row['id'], 'status': status, 'checked_at': stamp,
             'next_check': stamp + (HEALTHY_INTERVAL if status == 'healthy' else RETRY_INTERVAL)}
    if status == 'healthy':
        state.update(preview_url=detail, trusted_pixels=verified, blocked=False, failures=0, detail='')
    else:
        failures = previous.get('failures', 0) + 1
        state.update(detail=detail, failures=failures, blocked=bool(previous.get('blocked') or
                     status == 'unavailable' or failures >= 4))
    return state


def refresh_due(rows, limit=None):
    stamp = int(time.time())
    due = [(row, state) for row in rows if (state := _state(row)).get('next_check', 0) <= stamp]
    due.sort(key=lambda item: item[1].get('next_check', 0))
    counts = Counter()
    for row, previous in due[:limit]:
        state = _refresh(row, previous, stamp)
        _save(row, state)
        counts[state['status']] += 1
    return dict(counts)


def health_issues(rows):
    issues = []
    for row in rows:
        state = _state(row)
        if state.get('status') in {'retry', 'unavailable'}:
            issues.append({'id': row['id'], 'source_url': row['source_url'], 'detail': state.get('detail', ''),
                           'blocked': state.get('blocked', False)})
    return issues
