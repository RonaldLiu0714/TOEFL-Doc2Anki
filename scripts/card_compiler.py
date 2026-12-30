"""Pure-Python card HTML compiler, mustache renderer, and anti-spoiler verifier."""

import html
import json
import os
import re
from pathlib import Path

from vocabulary import build_derivative_regex, build_word_regex

DECK_ID = 1778692557914
NT_ID = 1793126107942
OUTPUT_DECK_ID = 1796878818523
OUTPUT_NT_ID = 1796878818525

DEFAULT_READING_DECK = 'Word'
READING_MODEL = '背單字'
DEFAULT_OUTPUT_DECK = 'Word Output'
OUTPUT_MODEL = '背單字（輸出）'
ALLOWED_DEFAULT_DECKS = {DEFAULT_READING_DECK, DEFAULT_OUTPUT_DECK}

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREVIEW_TEMPLATES_PATH = os.path.join(SKILL_DIR, 'resources', 'card_preview_templates.json')

_COND_BLOCK_RE = re.compile(r'\{\{#([A-Za-z0-9_]+)\}\}((?:(?!\{\{#).)*?)\{\{/\1\}\}', re.S)
_SIMPLE_TAG_RE = re.compile(r'\{\{([A-Za-z0-9_]+)\}\}')


def validate_allowed_html(s, ctx):
    if '[sound:' in s.lower() or '（参考）' in s or '（推定）' in s or '（已核实）' in s:
        raise ValueError(f'{ctx}: forbidden marker in {s!r}')
    if not re.fullmatch(r'(?:[^<>]|<b>[^<>]+</b>)*', s):
        raise ValueError(f'{ctx}: only paired <b> tags are allowed in {s!r}')


def validate_items(items):
    from vocabulary import word_key

    seen = set()
    for item in items:
        w = item['word'].strip()
        assert w, 'Empty word'
        for key in ('word', 'ipa'):
            validate_allowed_html(item[key], f'{w} {key}')
            if '<' in item[key]:
                raise ValueError(f'{w}: {key} must be plain text')
        if not re.fullmatch(r'(?:\[sound:[^<>\[\]\r\n]+\])*', item.get('audio', '')):
            raise ValueError(f'Invalid audio on {w}')
        wl = word_key(w)
        assert wl not in seen, f'Duplicate word in input JSON: {w}'
        seen.add(wl)
        tag = item['tag']
        assert tag in ('A', 'B', 'C'), f'Invalid tag on {w}: {tag}'
        assert item['ipa'].strip() and '/' in item['ipa'] and '<' not in item['ipa'], f'Invalid IPA on {w}'
        assert re.match(r'^(A1|A2|B1|B2|C1|C2)$', item['level']), f'Invalid CEFR on {w}: {item["level"]}'
        assert 1 <= len(item['core']) <= 3 and len(item['core']) == len(item['senses']), f'Core/Senses mismatch on {w}'
        if tag == 'C':
            assert len(item['core']) == 1, f'Tag C must have 1 sense on {w}'
        for c in item['core']:
            assert c['pos'].strip() and c['gloss'].strip()
            validate_allowed_html(c['pos'], f'{w} core.pos')
            validate_allowed_html(c['gloss'], f'{w} core.gloss')
            validate_allowed_html(c.get('cue', ''), f'{w} core.cue')
        for s in item['senses']:
            assert s['pos'].strip() and s['title'].strip()
            validate_allowed_html(s['pos'], f'{w} sense.pos')
            assert s['ex_en'].strip() and '<b>' in s['ex_en'], f'Missing <b> in ex_en on {w}'
            assert s['ex_zh'].strip() and '<b>' in s['ex_zh'], f'Missing <b> in ex_zh on {w}'
            validate_allowed_html(s['title'], f'{w} sense.title')
            validate_allowed_html(s.get('usage', ''), f'{w} sense.usage')
            validate_allowed_html(s['ex_en'], f'{w} sense.ex_en')
            validate_allowed_html(s['ex_zh'], f'{w} sense.ex_zh')
            if tag in ('A', 'B'):
                assert len(s.get('collocations', [])) >= 1, f'Missing collocations on {w}'
            if tag == 'A':
                assert s.get('usage', '').strip(), f'Tag A missing usage on {w}'
            for col_item in s.get('collocations', []):
                assert col_item['en'].strip() and col_item['zh'].strip()
                validate_allowed_html(col_item['en'], f'{w} col.en')
                validate_allowed_html(col_item['zh'], f'{w} col.zh')
        ex = item.get('extra', {})
        for k in ('syn', 'deriv', 'tip'):
            validate_allowed_html(ex.get(k, ''), f'{w} extra.{k}')


def compile_core(core):
    if len(core) == 1:
        c = core[0]
        cue = f' <span class="cue">（{c["cue"]}）</span>' if c.get('cue') else ''
        return f'<div class="core-single"><span class="pos">{c["pos"]}</span> <strong class="kw">{c["gloss"]}</strong>{cue}</div>'
    lis = []
    for c in core:
        cue = f' <span class="cue">（{c["cue"]}）</span>' if c.get('cue') else ''
        lis.append(f'<li><span class="pos">{c["pos"]}</span> <strong class="kw">{c["gloss"]}</strong>{cue}</li>')
    return '<ol class="core-list">' + ''.join(lis) + '</ol>'


def compile_senses(senses, tag):
    if tag == 'C':
        s = senses[0]
        return f'<div class="sense-card sense-lite"><div class="sense-ex">{s["ex_en"]}</div><div class="ex-zh">{s["ex_zh"]}</div></div>'
    blocks = []
    multi = len(senses) > 1
    for i, s in enumerate(senses, 1):
        num = f'<span class="sense-num">{i}.</span> ' if multi else ''
        head = f'<div class="sense-head">{num}<span class="pos">{s["pos"]}</span> <strong class="sense-title">{s["title"]}</strong></div>'
        usage = f'<div class="sense-usage"><span class="lbl lbl-usage">用法</span>{s["usage"]}</div>' if s.get('usage') else ''
        collocs = ''
        if s.get('collocations'):
            items = ''.join(
                f'<span class="colloc-item"><strong class="colloc-en">{c["en"]}</strong> <span class="colloc-zh">{c["zh"]}</span></span>'
                for c in s['collocations']
            )
            collocs = f'<div class="sense-colloc"><span class="lbl lbl-colloc">搭配</span>{items}</div>'
        ex = f'<div class="sense-ex">{s["ex_en"]}</div><div class="ex-zh">{s["ex_zh"]}</div>'
        blocks.append(f'<div class="sense-card">{head}{usage}{collocs}{ex}</div>')
    return ''.join(blocks)


def compile_extra(extra):
    lines = []
    for key, label in [('tip', '辨析'), ('syn', '同义'), ('deriv', '派生')]:
        val = (extra.get(key) or '').strip()
        if val:
            lines.append(f'<div class="extra-line"><span class="extra-lbl">{label}</span>{val}</div>')
    return ''.join(lines)


def mask_target_word(text, word, blank_html='[ _____ ]', allow_derivative=False):
    pat = build_word_regex(word)
    plain = re.sub(r'</?b>', '', text)
    masked, count = pat.subn(blank_html, plain)
    if count > 0:
        return masked, True
    if allow_derivative:
        deriv_pat = build_derivative_regex(word)
        if deriv_pat is not None:
            masked, count = deriv_pat.subn(blank_html, plain)
            if count > 0:
                return masked, True
    return plain, False


def _mask_cue(cue_text, word):
    if not cue_text:
        return ''
    out = build_word_regex(word).sub('[ _____ ]', cue_text)
    deriv_pat = build_derivative_regex(word)
    if deriv_pat is not None:
        out = deriv_pat.sub('[ _____ ]', out)
    return out


def compile_reverse_prompt(core, word):
    if len(core) == 1:
        c = core[0]
        cue_txt = _mask_cue(c.get('cue', ''), word)
        cue = f' <span class="cue">（{cue_txt}）</span>' if cue_txt else ''
        return f'<div class="core-single"><span class="pos">{c["pos"]}</span> <strong class="kw">{c["gloss"]}</strong>{cue}</div>'
    lis = []
    for c in core:
        cue_txt = _mask_cue(c.get('cue', ''), word)
        cue = f' <span class="cue">（{cue_txt}）</span>' if cue_txt else ''
        lis.append(f'<li><span class="pos">{c["pos"]}</span> <strong class="kw">{c["gloss"]}</strong>{cue}</li>')
    return '<ol class="core-list">' + ''.join(lis) + '</ol>'


def compile_reverse_colloc(senses, word):
    deriv_pat = build_derivative_regex(word)
    items = []
    for s in senses:
        collocs = s.get('collocations') or []
        if not collocs:
            continue
        chosen = None
        masked_en = None
        # 1. Prefer first collocation containing the exact/inflected target word/phrase
        for c in collocs:
            m_en, hit = mask_target_word(c['en'], word, '[ _____ ]', allow_derivative=False)
            if hit:
                chosen, masked_en = c, m_en
                break
        # 2. Fallback: first collocation containing a derivational family member
        if chosen is None:
            for c in collocs:
                m_en, hit = mask_target_word(c['en'], word, '[ _____ ]', allow_derivative=True)
                if hit:
                    chosen, masked_en = c, m_en
                    break
        # 3. Skip collocations where the target cannot be masked (avoid accidental spoilers)
        if chosen is None:
            continue
        # Ensure no remaining derivative occurrence leaks in the selected collocation
        if deriv_pat is not None:
            masked_en = deriv_pat.sub('[ _____ ]', masked_en)
        items.append(
            f'<span class="colloc-item"><strong class="colloc-en">{masked_en}</strong> '
            f'<span class="colloc-zh">{chosen["zh"]}</span></span>'
        )
    return ''.join(items)


def compile_cloze_prompt(senses, word):
    blocks = []
    for s in senses[:2]:
        masked_en, hit = mask_target_word(s['ex_en'], word, '<span class="cloze-blank">[ _____ ]</span>')
        if not hit:
            # Fallback: mask first bolded segment in ex_en
            masked_en = re.sub(r'<b>.*?</b>', '<span class="cloze-blank">[ _____ ]</span>', s['ex_en'], count=1)
            masked_en = re.sub(r'</?b>', '', masked_en)
        blocks.append(
            f'<div class="cloze-item">'
            f'<div class="cloze-en">{masked_en}</div>'
            f'<div class="cloze-zh"><span class="pos">{s["pos"]}</span> {s["ex_zh"]}</div>'
            f'</div>'
        )
    return ''.join(blocks)


def build_word_hint(word):
    parts = word.strip().split()
    hints = []
    total_letters = sum(len(p) for p in parts)
    for p in parts:
        if len(p) <= 1:
            hints.append(p)
        else:
            hints.append(p[0] + ' ' + ' '.join(['_'] * (len(p) - 1)))
    return f'{"   ".join(hints)}  ({total_letters} letters)'


def parse_tag_filter(raw):
    if raw is None:
        return set()
    val = raw.strip().lower()
    if val in ('all', '*'):
        return {'A', 'B', 'C'}
    tags = {t.strip().upper() for t in raw.split(',') if t.strip()}
    for t in tags:
        assert t in ('A', 'B', 'C'), f'Invalid tag filter: {t!r}'
    return tags


def strip_front_visible(q_html):
    s = re.sub(r'<style>.*?</style>', ' ', q_html, flags=re.S)
    s = re.sub(r'<script>.*?</script>', ' ', s, flags=re.S)
    s = re.sub(r'<[^>]+>', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def _strip_scripts(frag):
    return re.sub(r'<script>.*?</script>', '', frag, flags=re.S)


def compile_reading_fields(item, audio=None):
    return {
        'Word': item['word'].strip(),
        'IPA': item['ipa'].strip(),
        'Level': item['level'].strip(),
        'Core': compile_core(item['core']),
        'Senses': compile_senses(item['senses'], item['tag']),
        'Extra': compile_extra(item.get('extra', {})),
        'Audio': item.get('audio', '') if audio is None else audio,
    }


def compile_output_fields(item, en_rev, en_cloze, audio=None):
    w = item['word'].strip()
    return {
        'Word': w,
        'IPA': item['ipa'].strip(),
        'Level': item['level'].strip(),
        'Core': compile_core(item['core']),
        'ReversePrompt': compile_reverse_prompt(item['core'], w),
        'ReverseColloc': compile_reverse_colloc(item['senses'], w),
        'ClozePrompt': compile_cloze_prompt(item['senses'], w),
        'WordHint': build_word_hint(w),
        'Senses': compile_senses(item['senses'], item['tag']),
        'Extra': compile_extra(item.get('extra', {})),
        'Audio': item.get('audio', '') if audio is None else audio,
        'EnableReverse': '1' if en_rev else '',
        'EnableCloze': '1' if en_cloze else '',
    }


def load_preview_templates(path=PREVIEW_TEMPLATES_PATH):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def render_mustache(template, fields, tags):
    tags_str = ' '.join(tags) if isinstance(tags, (list, tuple)) else str(tags)
    ctx = {**fields, 'Tags': tags_str}
    out = template
    while True:
        updated = _COND_BLOCK_RE.sub(
            lambda m: m.group(2) if str(ctx.get(m.group(1), '')).strip() else '',
            out,
        )
        if updated == out:
            break
        out = updated
    return _SIMPLE_TAG_RE.sub(lambda m: str(ctx.get(m.group(1), '')), out)


def verify_compiled_note(model_name, fields, tags, deck_name=None, templates=None):
    """Verify exact field keys, template rendering, and output anti-spoiler."""
    if templates is None:
        templates = load_preview_templates()
    if model_name not in templates:
        raise ValueError(f'Unknown note type for verification: {model_name!r}')
    spec = templates[model_name]
    expected_fields = set(spec['fields'])
    actual_fields = set(fields.keys())
    if actual_fields != expected_fields:
        raise ValueError(
            f'{model_name}: field mismatch (expected {sorted(expected_fields)}, got {sorted(actual_fields)})'
        )

    is_output = model_name == OUTPUT_MODEL
    if deck_name is None:
        deck_name = DEFAULT_OUTPUT_DECK if is_output else DEFAULT_READING_DECK
    tag_str = ' '.join(tags) if isinstance(tags, (list, tuple)) else str(tags)
    word = fields['Word']
    pat = build_word_regex(word)
    deriv_pat = build_derivative_regex(word)

    active_templates = []
    if is_output:
        if fields.get('EnableReverse', '').strip():
            active_templates.append(('反向輸出卡', 0))
        if fields.get('EnableCloze', '').strip():
            active_templates.append(('語境挖空卡', 1))
    else:
        active_templates.append(('卡片 1', 0))

    rendered = []
    spoiler_hits = []
    for tmpl_name, ord_idx in active_templates:
        tmpl = spec['templates'][tmpl_name]
        q = render_mustache(tmpl['Front'], fields, tags)
        a = render_mustache(tmpl['Back'], fields, tags)
        if not q.strip() or not a.strip() or '{{' in q or '{{' in a:
            raise ValueError(f'{word} ({tmpl_name}): invalid or unresolved template rendering')
        if is_output:
            vis = strip_front_visible(q)
            m_exact = pat.search(vis)
            if m_exact:
                spoiler_hits.append((word, ord_idx, 'exact', m_exact.group(), vis[:120]))
            elif deriv_pat is not None:
                m_deriv = deriv_pat.search(vis)
                if m_deriv:
                    spoiler_hits.append((word, ord_idx, 'derivative', m_deriv.group(), vis[:120]))
        rendered.append({
            'kind': 'output' if is_output else 'reading',
            'deck': deck_name,
            'template': tmpl_name,
            'word': word,
            'tag': tag_str,
            'q': q,
            'a': a,
        })
    if spoiler_hits:
        raise ValueError(f'Spoiler detected on output card fronts: {spoiler_hits[:5]}')
    return rendered


def render_preview_html(cards, card_css):
    read_count = sum(1 for c in cards if c['kind'] == 'reading')
    out_count = sum(1 for c in cards if c['kind'] == 'output')
    blocks = []
    for idx, c in enumerate(cards, 1):
        kind = c['kind']
        w = html.escape(c['word'])
        tmpl = html.escape(c['template'])
        deck = html.escape(c['deck'])
        tag = html.escape(c['tag'])
        q = _strip_scripts(c['q'])
        a = _strip_scripts(c['a'])
        blocks.append(
            f'<section class="pv-item" data-kind="{kind}">'
            f'<div class="pv-meta">#{idx} · <strong>{w}</strong> · {deck} / {tmpl} · Tag {tag}</div>'
            f'<div class="pv-pair">'
            f'<div class="pv-side"><div class="pv-side-lbl">正面</div><div class="card">{q}</div></div>'
            f'<div class="pv-side"><div class="pv-side-lbl">背面</div><div class="card">{a}</div></div>'
            f'</div></section>'
        )
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TOEFL Doc2Anki 預覽（{len(cards)} 張卡）</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", Arial, sans-serif; background: #DCEAF8; color: #16304B; }}
body.nightMode {{ background: #091320; color: #E2ECF7; }}
.pv-bar {{ position: sticky; top: 0; z-index: 20; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 16px; background: rgba(250,253,254,0.95); border-bottom: 1px solid #C4DEF6; backdrop-filter: blur(8px); }}
body.nightMode .pv-bar {{ background: rgba(14,26,43,0.95); border-bottom-color: #253C5C; }}
.pv-title {{ font-weight: 700; font-size: 14px; }}
.pv-controls {{ display: flex; flex-wrap: wrap; gap: 6px; }}
.pv-btn {{ border: 1px solid #B7D4F0; background: #FFFFFF; color: #16304B; border-radius: 999px; padding: 4px 11px; font-size: 12px; font-weight: 600; cursor: pointer; }}
.pv-btn.active {{ background: #2563EB; border-color: #2563EB; color: #FFFFFF; }}
body.nightMode .pv-btn {{ background: #142338; border-color: #2B456B; color: #E2ECF7; }}
body.nightMode .pv-btn.active {{ background: #3B82F6; border-color: #3B82F6; color: #FFFFFF; }}
.pv-list {{ max-width: 1220px; margin: 16px auto 40px; padding: 0 14px; display: flex; flex-direction: column; gap: 20px; }}
.pv-item.hidden {{ display: none; }}
.pv-meta {{ font-size: 12px; font-weight: 600; color: #456585; margin-bottom: 6px; }}
body.nightMode .pv-meta {{ color: #9CB6D4; }}
.pv-pair {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; align-items: start; }}
.mobile .pv-pair {{ grid-template-columns: 390px; justify-content: center; }}
@media (max-width: 900px) {{ .pv-pair {{ grid-template-columns: 1fr; }} }}
.pv-side {{ border: 1px solid #C4DEF6; border-radius: 14px; overflow: hidden; }}
body.nightMode .pv-side {{ border-color: #253C5C; }}
.pv-side-lbl {{ font-size: 11px; font-weight: 700; letter-spacing: 0.8px; padding: 4px 12px; background: #EBF4FC; color: #456585; border-bottom: 1px solid #DCEBF9; }}
body.nightMode .pv-side-lbl {{ background: #112035; color: #829EC0; border-bottom-color: #253C5C; }}
/* ===== Anki Note Type CSS ===== */
{card_css}
</style>
</head>
<body>
<header class="pv-bar">
  <div class="pv-title">TOEFL Doc2Anki 預覽 · 共 {len(cards)} 張（閱讀 {read_count} / 輸出 {out_count}）</div>
  <div class="pv-controls">
    <button class="pv-btn active" data-filter="all">全部</button>
    <button class="pv-btn" data-filter="reading">閱讀</button>
    <button class="pv-btn" data-filter="output">輸出</button>
    <button class="pv-btn" id="toggleTheme">深色模式</button>
    <button class="pv-btn" id="toggleMobile">手機寬度</button>
  </div>
</header>
<main class="pv-list" id="pvList">
{''.join(blocks)}
</main>
<script>
(function(){{
  var map = {{A:['badge-a','A · 重点掌握'], B:['badge-b','B · 熟悉'], C:['badge-c','C · 了解即可']}};
  document.querySelectorAll('.mastery-badge[data-tags]').forEach(function(el){{
    var t = (el.getAttribute('data-tags') || '').trim().split(/\\s+/);
    var ok = false;
    for (var i = 0; i < t.length; i++) {{
      if (map[t[i]]) {{
        el.className = 'mastery-badge ' + map[t[i]][0];
        el.textContent = map[t[i]][1];
        ok = true;
        break;
      }}
    }}
    if (!ok) el.style.display = 'none';
  }});
  document.querySelectorAll('[data-filter]').forEach(function(btn){{
    btn.addEventListener('click', function(){{
      var f = btn.getAttribute('data-filter');
      document.querySelectorAll('[data-filter]').forEach(function(b){{ b.classList.toggle('active', b === btn); }});
      document.querySelectorAll('.pv-item').forEach(function(item){{
        item.classList.toggle('hidden', f !== 'all' && item.getAttribute('data-kind') !== f);
      }});
    }});
  }});
  document.getElementById('toggleTheme').addEventListener('click', function(e){{
    var dark = document.body.classList.toggle('nightMode');
    document.querySelectorAll('.card').forEach(function(c){{ c.classList.toggle('nightMode', dark); }});
    e.currentTarget.classList.toggle('active', dark);
  }});
  document.getElementById('toggleMobile').addEventListener('click', function(e){{
    var mob = document.getElementById('pvList').classList.toggle('mobile');
    e.currentTarget.classList.toggle('active', mob);
  }});
}})();
</script>
</body>
</html>
"""
