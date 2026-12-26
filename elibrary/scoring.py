"""Current four-level requirement. Original fuzzy engine is kept separately."""
from .affiliation import ALIASES,normalize,_name_key
from .confidence import evaluate_confidence

def evaluate_article(article,target_id,target_name,trusted_list=True):
    authors=article.get('authors',[])
    orgs=article.get('affiliations',[])
    available=bool(authors and orgs)
    normalized={normalize(a) for a in ALIASES}
    by_index={str(o['index']):o['name'] for o in orgs if o.get('name')}
    has_pgniu=any(normalize(o['name']) in normalized for o in orgs if o.get('name'))
    matches=[a for a in authors if str(a.get('author_id') or '')==str(target_id)]
    name_level='author_id'
    if not matches:
        matches=[a for a in authors if not a.get('author_id') and a.get('full_name') and normalize(a['full_name'])==normalize(target_name)]
        name_level='full'
    if not matches and trusted_list:
        matches=[a for a in authors if not a.get('author_id') and _name_key(a.get('name',''))==_name_key(target_name)]
        name_level='initials'
    if len(matches)!=1:
        verdict=evaluate_confidence(name_level='none',affiliation_level='unlinked_pgniu' if has_pgniu else 'none',data_available=available)
        return {**verdict,'affiliation':'','author_verified':False,'name_level':'none','affiliation_level':'unlinked_pgniu' if has_pgniu else 'none'}
    indices=[str(n) for n in matches[0].get('affiliation_indices',[])]
    names=[by_index[n] for n in indices if n in by_index]
    complete=bool(names) and not(set(indices)-set(by_index))
    linked_pgniu=any(normalize(n) in normalized for n in names)
    level='linked_pgniu' if linked_pgniu else ('other' if complete else ('unlinked_pgniu' if has_pgniu else 'unknown'))
    verdict=evaluate_confidence(name_level=name_level,affiliation_level=level,data_available=available and (complete or linked_pgniu))
    return {**verdict,'affiliation':'; '.join(names),'author_verified':name_level in ['full','author_id'],
            'name_level':name_level,'affiliation_level':level}
