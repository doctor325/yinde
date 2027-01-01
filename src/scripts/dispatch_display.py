"""Display source-local findings separately from unverified model prose."""
from html import escape


STYLE = """
html{scroll-padding-top:4rem;background:#f8f7f2;color:#263d38}
body{max-width:49rem;margin:0 auto;padding:0 1.25rem 5rem;font:1rem/1.8 system-ui}
header{position:sticky;top:0;background:#f8f7f2;border-bottom:1px solid #dddcd3;
display:flex;justify-content:space-between;align-items:center;padding:.75rem 0}
header b,h2,h3,blockquote{font-family:Georgia,"Songti SC",SimSun,serif}
header b{letter-spacing:.12em}h2{line-height:1.5;margin-top:2rem}
a,summary{color:#196452;text-underline-offset:.22em;cursor:pointer}
section,article{padding:1rem 0;border-bottom:1px solid #dddcd3}
aside,article:target{background:#eaf1ea;border-radius:.5rem;padding:.85rem 1rem}
aside.conflict{background:#f8e8dd;color:#833d21}
blockquote{white-space:pre-wrap;margin:.7rem 0;line-height:2}
small{color:#586962}details{margin-top:1rem}pre{white-space:pre-wrap}
p{margin:.5rem 0}article:target mark{background:#ffe8a4}
"""


def links(keys):
    return ' '.join(f'<a href="#{escape(k)}">[{escape(k)}]</a>' for k in keys)


def findings(review, evidence):
    titles = {u['id']: u['title'] for u in evidence}
    scenes = set()
    status = review['claim_status']
    labels = {'conflict': '回答与引用不符', 'partial': '部分说法有依据',
              'insufficient': '引用不足以回答', 'unparsed': '暂时无法核对这种表述',
              'equivalent': '所核字段的数值一致', 'literal_match': '所核字段与原句一致'}
    lines = [f'<aside class="{escape(status)}"><strong>{labels.get(status, "仍需核对")}</strong>']
    for row in review['rows']:
        d = row['detail']
        if d['result'] == 'echo':
            continue
        if d['result'] in ('literal_match', 'equivalent'):
            lines.append(f"<p>{escape(row['text'])}</p>")
        elif d.get('field') == 'family_appeal':
            anchor = d.get('identity')
            if anchor:
                lines.append(f"<p>同段前文出现全名 {escape(d['sender'])}。{links([anchor['id']])}</p>"
                             f"<blockquote>{escape(anchor['quote'])}</blockquote>")
            lines.append(f"<p>原文写明遣子{escape(d['envoy'])}向{escape(d['recipient'])}求救。"
                         f"「{escape(d['short'])}」是否指{escape(d['sender'])}仍需核对。"
                         f"{links([d['evidence']['id']])}</p><blockquote>{escape(d['evidence']['quote'])}</blockquote>")
        elif d.get('field') == 'envoy_list':
            note = '草稿颠倒了双方。' if d['result'] == 'role_mismatch' else '草稿未列全使者。'
            lines.append(f"<p>原文记载{escape(d['sender'])}派{escape('、'.join(d['envoys']))}向"
                         f"{escape(d['recipient'])}求援。{note} {links([d['evidence']['id']])}</p>"
                         f"<blockquote>{escape(d['evidence']['quote'])}</blockquote>")
        elif d['result'] == 'action_conflict':
            ref = d['evidence']
            lines.append(f"<p>原文记载送去做人质，不能据此认定为求救。{links([ref['id']])}</p>"
                         f"<blockquote>{escape(ref['quote'])}</blockquote>")
        elif d['result'] == 'count_conflict':
            lines.append(f"<p>原文为 {d['cited']} 人，回答写成 {d['stated']} 人。</p>")
        elif d.get('field') == 'kinship':
            lines.append(f"<p>原文写作「{escape(d['value'])}」，可核对亲属关系，完整姓名仍缺旁证。</p>")
        elif row['missing']:
            lines.append('<p>尚缺直接记载派遣经过的引文 · ' +
                         '、'.join(escape(name) for name in row['missing']) + '</p>')
        for source in d.get('by_source', []):
            envoy = {'explicit': '原句写明' + escape(source.get('written', '')),
                     'later_short_form_only': '后文仅见简称，使者身份待核'}
            place = {'explicit': '原句明写目的地', 'via_garrison': '目的地由驻地和求援对象推断'}
            keys = row['direct'][source['book']]
            title = escape(titles[keys[0]])
            lines.append(f"<p><b>{title}</b> {links(keys)} {envoy.get(source['envoy'], '使者待核')} · "
                         f"{place.get(source['destination'], '目的地待核')}</p>"
                         f"<blockquote>{escape(source['quote'])}</blockquote>")
            if source.get('scene'):
                scenes.add(source['scene'])
        if not d.get('by_source') and not row['missing'] and row['direct']:
            lines.append(links([key for keys in row['direct'].values() for key in keys]))
    for scene in sorted(scenes):
        lines.append(f'<small>守{escape(scene)}的背景仍需其他原文核实。</small>')
    return '\n'.join(dict.fromkeys(lines)) + '</aside>'
