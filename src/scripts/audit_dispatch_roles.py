"""Offline role contrasts for cited appeals. No model, search or production imports this."""
from scripts.biography_context_probe import normalize
from scripts.dispatch_role_events import assess, extract
from search import punctuated
from search.polity_evidence import Sources


def role_pair(question, claim, ref):
    return assess(question, claim, extract(ref))


def replay():
    with punctuated.connect() as db:
        sources = Sources(None, db, {})
        for pid, rev, idx, cases in [
            (22606, 2645530, 23, [('荀崧', '周访', '灌', 'envoy_supported'),
                                 ('周访', '荀崧', '抚', 'response_as_appeal')]),
            (22649, 1491859, 1, [('谯纵', '姚兴', '姚赏', 'unnamed_envoy'),
                                 ('谯纵', '姚兴', '王敏', 'unnamed_envoy')])]:
            page, blocks = sources.page(pid)
            assert int(page['revision_id']) == rev
            text = blocks[idx]['text']
            ref = dict(quote=text, layer='body', title=page['title'], id='X', ranges=[[idx, 0, len(text)]])
            events = extract(ref)
            assert len(events) == 1
            for sender, target, candidate, expected in cases:
                q = f'《晋书》里{sender}派谁向{target}求救？'
                claim = q.replace('谁', candidate).replace('？', '。')
                result = assess(q, claim, events)
                print(sender, candidate, result)
                assert result and result['label'] == expected
                def excerpt(key):
                    block, start, end = result[key]
                    return blocks[block]['text'][start:end]
                if expected == 'unnamed_envoy':
                    assert result['envoy'] is None and '遣使乞師' in excerpt('request')
                    assert candidate in normalize(excerpt('response'))
                else:
                    assert excerpt('identity') == '荀崧' and result['recipients'] == ['石览', '周访']
                    assert not assess(q.replace('周访', '吴访'), claim.replace('周访', '吴访'), events)
                    assert not assess(q, claim, events + events)
                    assert '小女灌' in excerpt('request') and '遣子撫' in excerpt('response')
                    for old, new in [('俱救崧', '俱救張'), ('使其小女', '未使小女'), ('訪即遣', '覽即遣'),
                                     ('荀崧，字', '王崧，字'), ('會石覽', '會李某')]:
                        assert old in text and not role_pair(q, claim, dict(ref, quote=text.replace(old, new)))


if __name__ == '__main__':
    from scripts.audit_dispatch_response import replay as replay_previous
    replay()
    replay_previous()
