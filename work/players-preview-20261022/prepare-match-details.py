"""Read saved JSON only. Add whitelisted ten-player details for this fixed preview snapshot."""
from pathlib import Path
from collections import defaultdict,Counter
import json,hashlib,math,sqlite3,sys,argparse
ROOT=Path(__file__).parent;PROJECT=ROOT.parent.parent
sys.path.insert(0,str(PROJECT/'app'))
from awards import annotate_awards
from project_paths import database_path
sys.path.insert(0,str(PROJECT/'scripts'))
from snapshot_io import FULL,load_full
from build_cache import digest,implementation_key
from snapshot_io import write_json, write_bytes
def number(v):return v if type(v) in (int,float) and math.isfinite(v) and v>=0 else None
def signature(start,duration,p,raw=False):
 keys=['championId','kills','deaths','assists','win'] if raw else ['champion_id','kills','deaths','assists','win']
 return (start,duration,*(p.get(k) for k in keys))
# Keep only scoring, identity and display inputs in the private projection.
# A summary revision comes from the collector's payload_hash, never its timestamp alone.
FIELDS = ('participantId', 'teamId', 'puuid', 'championId', 'kills', 'deaths', 'assists', 'win',
          'totalDamageDealtToChampions', 'totalDamageTaken', 'totalHealsOnTeammates',
          'totalDamageShieldedOnTeammates', 'timeCCingOthers', 'riotIdGameName', 'summonerName',
          'goldEarned', 'pentaKills', *(f'item{i}' for i in range(7)),
          *(f'playerAugment{i}' for i in range(1,7)))


def read_cache(path):
    try:
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def sqlite_summaries(path, wanted, target_times, incremental):
    cache_path = PROJECT / 'work/build/cache/summary-inputs.json'
    saved = read_cache(cache_path) if incremental else {}
    old = saved.get('rows', {}) if saved.get('fields') == list(FIELDS) else {}
    if old and saved.get('sha256') != digest(old):
        old = {}
    rows = {}
    db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=15)
    try:
        db.execute('PRAGMA mmap_size=5368709120')
        db.execute('BEGIN')
        versions = defaultdict(list)
        for key, route, sha, fetched in db.execute(
                "SELECT match_key,route,payload_hash,fetched_at FROM source_payloads "
                "WHERE kind='summary' ORDER BY match_key,fetched_at,route"):
            versions[key].append((route, sha, fetched))
        for key, revisions in versions.items():
            mid = 'm-' + hashlib.sha256(key.encode()).hexdigest()[:20]
            if mid not in wanted:
                continue
            revision = digest(revisions)
            cached = old.get(mid)
            if cached and cached[0] == revision:
                rows[mid] = cached
                continue
            for route, _, _ in reversed(revisions):
                payload, = db.execute("SELECT payload FROM source_payloads WHERE kind='summary' "
                                      "AND match_key=? AND route=?", (key, route)).fetchone()
                try:
                    raw = json.loads(payload)
                    raw = raw.get('json', raw)
                except (TypeError, ValueError):
                    continue
                if raw.get('queueId') != 2400 or raw.get('gameMode') != 'KIWI':
                    continue
                if key != f"{raw.get('platformId')}_{raw.get('gameId')}":
                    continue
                people = raw.get('participants', [])
                if (len(people) != 10 or sorted(Counter(x.get('teamId') for x in people).values()) != [5,5]
                        or len({x.get('participantId') for x in people}) != 10):
                    continue
                rows[mid] = [revision, raw['gameStartTimestamp'], raw['gameDuration'],
                             [[x.get(k) for k in FIELDS] for x in people]]
                break
    finally:
        db.close()
    if rows != old:
        write_json(cache_path, {'fields': FIELDS, 'rows': rows, 'sha256': digest(rows)})
    for mid, (revision, start, duration, people) in rows.items():
        if start in target_times:
            yield mid, {'gameStartTimestamp': start, 'gameDuration': duration, 'queueId': 2400,
                        'gameMode': 'KIWI', 'participants': [dict(zip(FIELDS, x)) for x in people],
                        '_revision': revision}


def pack_name(start):
    # Stable two-hour windows keep recent inserts local and mobile downloads small.
    return 'pack-' + str(start // 7200000)


def load_packs(dest, saved):
    details = {}
    for name, expected in saved.items():
        if not name.startswith('pack-') or not name[5:].isdigit():
            continue
        try:
            raw = (dest / (name + '.json')).read_bytes()
            if hashlib.sha256(raw).hexdigest() == expected:
                details.update(json.loads(raw))
        except (OSError, ValueError):
            pass
    return details


def save_packs(dest, bundle):
    packs = defaultdict(dict)
    for mid, detail in bundle.items():
        packs[pack_name(detail['started_ms'])][mid] = detail
    hashes = {}
    for name, rows in packs.items():
        payload = json.dumps(rows, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
        hashes[name] = hashlib.sha256(payload).hexdigest()
        path = dest / (name + '.json')
        if not path.exists() or path.read_bytes() != payload:
            write_bytes(path, payload)
    for stale in dest.glob('pack-*.json'):
        if stale.stem not in packs:
            stale.unlink()
    return hashes


def prepare(source=FULL,incremental=False):
 snapshot=load_full(source);payload=Path(source).read_bytes()
 profiles=[*snapshot['players'],*[dict(c,id='shared-'+c['id']) for c in snapshot['companions'] if c['name'] not in {p['name'] for p in snapshot['players']}]]
 target_times={m.get('started_ms') for p in profiles for m in p.get('recent',[])}
 raws={};skipped=0
 for directory in [database_path(PROJECT).parent/'raw']:
  for file in directory.glob('*.json'):
   try:r=json.loads(file.read_text(encoding='utf-8'));r=r.get('json',r)
   except (OSError,ValueError):skipped+=1;continue
   if r.get('queueId')!=2400 or r.get('gameMode')!='KIWI' or r.get('gameStartTimestamp') not in target_times:continue
   participants=r.get('participants',[]);counts=Counter(x.get('teamId') for x in participants)
   if len(participants)!=10 or sorted(counts.values())!=[5,5] or len({x.get('participantId') for x in participants})!=10:continue
   key=f"{r.get('platformId')}_{r.get('gameId')}";public='m-'+hashlib.sha256(key.encode()).hexdigest()[:20]
   raws.setdefault(public,r)
 # Pilot keeps some complete summaries in SQLite instead of loose JSON. Read only the fixed snapshot's missing IDs.
 wanted={m['id'] for p in profiles for m in p.get('recent',[]) if m['id'].startswith('m-')}-raws.keys()
 dbpath=database_path(PROJECT)
 if wanted and dbpath.is_file():
  raws.update(sqlite_summaries(dbpath, wanted, target_times, incremental))
 candidates=defaultdict(list)
 for mid,r in raws.items():
  for player in r['participants']:
   sig=signature(r['gameStartTimestamp'],r['gameDuration'],player,True)
   candidates[sig].append((mid,player))
 aliases={};identities=defaultdict(set);missing=0;eligibility=defaultdict(set)
 for profile in profiles:
  rows={}
  for m in profile.get('recent',[]):
   sig=signature(m.get('started_ms'),m.get('duration'),m['player'])
   matches=candidates.get(sig,[])
   if m['id'].startswith('m-'):matches=[x for x in matches if x[0]==m['id']]
   if len(matches)!=1:missing+=1;continue
   mid,player=matches[0];rows[m['id']]={'file':mid,'slot':player['participantId'],'pack':pack_name(m['started_ms'])}
   eligibility[mid].add(m.get('stats_eligible') is True)
   if player.get('puuid'):identities[profile['id']].add(player['puuid'])
  aliases[profile['id']]=rows
 identity_to_profile={next(iter(ids)):p for p in profiles if len(ids:=identities[p['id']])==1}
 used={row['file'] for rows in aliases.values() for row in rows.values()}
 dest=ROOT/'public/matches';dest.mkdir(exist_ok=True)
 forbidden={'puuid','summonerId','accountId','riotIdTagline','gameId','platformId','match_key'}
 cache_path=PROJECT/'work/build/cache/match-details.json'
 cached=read_cache(cache_path) if incremental else {}
 old_details=load_packs(dest,cached.get('packs',{}))
 implementation=implementation_key(PROJECT/'app')+hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
 names={key:{'id':p['id'],'name':p['name']} for key,p in identity_to_profile.items()}
 context=digest([implementation,names])
 fresh={};bundle={};reused=0;evaluated=0;unavailable=Counter()
 for mid in sorted(used):
  r=raws[mid]
  assert len(eligibility[mid])==1,'inconsistent_snapshot_eligibility'
  input_key=digest([context,r.get('_revision') or r,sorted(eligibility[mid])])
  fresh[mid]=input_key
  if cached.get('inputs',{}).get(mid)==input_key and mid in old_details:
   reused+=1
   bundle[mid]=old_details[mid]
   performance=bundle[mid]['performance']
   if performance['available']:evaluated+=1
   else:unavailable[performance['reason']]+=1
   continue
  team_damage={team:sum(number(x.get('totalDamageDealtToChampions')) or 0 for x in r['participants'] if x['teamId']==team) for team in {x['teamId'] for x in r['participants']}}
  # Reuse the original pure scoring function. Do not invent a second MVP formula for the preview.
  scored={'stats_eligible':next(iter(eligibility[mid])),'queue_id':r['queueId'],'game_mode':r['gameMode'],'participants':[
   {'participant_id':x['participantId'],'team_id':x['teamId'],'win':x.get('win'),**{k:number(x.get(v)) for k,v in [('kills','kills'),('deaths','deaths'),('assists','assists'),('damage','totalDamageDealtToChampions'),('taken','totalDamageTaken'),('heal','totalHealsOnTeammates'),('cc_seconds','timeCCingOthers'),('shield_teammates','totalDamageShieldedOnTeammates')]}} for x in r['participants']]}
  annotate_awards(scored)
  if scored['performance']['available']:evaluated+=1
  else:unavailable[scored['performance']['reason']]+=1
  performances={x['participant_id']:x.get('performance') for x in scored['participants']}
  people=[]
  for raw in r['participants']:
   known=identity_to_profile.get(raw.get('puuid'));damage=number(raw.get('totalDamageDealtToChampions'))
   row={'slot':raw['participantId'],'team':raw['teamId'],'name':str((known or {}).get('name') or raw.get('riotIdGameName') or raw.get('summonerName') or '未记录昵称')[:80],
    'profile_id':known['id'] if known else None,'champion_id':number(raw.get('championId')),'win':raw.get('win') if type(raw.get('win')) is bool else None,
    **{key:number(raw.get(source)) for key,source in [('kills','kills'),('deaths','deaths'),('assists','assists'),('damage','totalDamageDealtToChampions'),('taken','totalDamageTaken'),('heal','totalHealsOnTeammates'),('shield','totalDamageShieldedOnTeammates'),('gold','goldEarned'),('penta_kills','pentaKills')]},
    'damage_share':damage/team_damage[raw['teamId']] if damage is not None and team_damage[raw['teamId']]>0 else None,
    'items':[number(raw.get('item'+str(i))) for i in range(7)],'augment_slots':[number(raw.get('playerAugment'+str(i))) for i in range(1,7)]}
   performance=performances[raw['participantId']]
   row['performance']={k:performance[k] for k in ['version','score','award','team_rank','tied']} if performance else None
   assert not forbidden&row.keys();people.append(row)
  result={'id':mid,'started_ms':r['gameStartTimestamp'],'duration':r['gameDuration'],'players':people,'performance':scored['performance']}
  bundle[mid]=result
 if missing:raise RuntimeError(f'unmatched_player_views: {missing}; refusing to publish incomplete details')
 write_json(cache_path,{'inputs':fresh,'packs':save_packs(dest,bundle)})
 write_json(PROJECT/'work/build/cache/details.bundle.json',{'build_id':snapshot['build_id'],'details':bundle})
 for stale in dest.glob('m-*.json'):
  if len(stale.stem)==22 and all(c in '0123456789abcdef' for c in stale.stem[2:]):stale.unlink()
 index={'version':3,'build_id':snapshot.get('build_id'),'snapshot_sha256':hashlib.sha256(payload).hexdigest(),'profiles':aliases,'coverage':{'matches':len(used),'player_views':sum(map(len,aliases.values())),'unmatched_views':missing}}
 (dest/'index.json').write_text(json.dumps(index,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
 # 按玩家拆索引：全量 index 有 880KB，而打开战报只需自己那几十 KB
 index_dir=dest/'index';index_dir.mkdir(exist_ok=True)
 for stale in index_dir.glob('*.json'):stale.unlink()
 for pid,rows in aliases.items():(index_dir/(pid+'.json')).write_text(json.dumps(rows,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
 (ROOT/'match-details-validation.json').write_text(json.dumps({**index['coverage'],'snapshot_sha256':index['snapshot_sha256'],'profiles':{p['name']:{'matched':len(aliases[p['id']]),'saved':len(p.get('recent',[]))} for p in profiles},'skipped_unreadable':skipped,'raw_identity_exported':False,'evaluated_matches':evaluated,'unavailable_awards':dict(unavailable)},ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps({**index['coverage'],'evaluated_matches':evaluated,'unavailable_awards':dict(unavailable),'reused_matches':reused,'rebuilt_matches':len(used)-reused},ensure_ascii=False))
if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('--snapshot',type=Path,default=FULL);ap.add_argument('--incremental',action='store_true');args=ap.parse_args();prepare(args.snapshot,args.incremental)
