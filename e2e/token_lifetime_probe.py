#!/usr/bin/env python3
"""Verify the long-turn token policy against the REAL isolated Hub, without LLM.

Only the cache age is simulated. JWTs are genuinely issued by the test Hub;
no signing/expiration policy or persisted configuration is changed.
"""
import json
from pathlib import Path
import shlex
import subprocess
import time

PROBE = r'''
import asyncio,base64,json,time
import httpx
from rpg_table.config import Settings
from rpg_table.sources import Sources
from rpg_table.agent_client import AgentClient

async def main():
    settings=Settings.from_env()
    assert settings.hub_origin == 'https://hub.jdr.test'
    issued=[]
    original=httpx.AsyncClient.send
    async def track(self,request,*args,**kwargs):
        if str(request.url).endswith('/api/v1/auth/service-token'):
            issued.append(True)
        return await original(self,request,*args,**kwargs)
    httpx.AsyncClient.send=track
    sources=Sources(settings)
    client=AgentClient(settings,sources)
    first=(await client.headers('e2e-lifetime-initial'))['Authorization']
    key=('gm-agents',('gm-agents:run',))
    token=sources.tokens[key][0]
    # Simulate a cache entry too old to safely cover a complete turn.
    sources.tokens[key]=(token,time.monotonic()+100)
    await asyncio.sleep(1.1)  # Ensure the issuer's iat changes even without jti.
    second=(await client.headers('e2e-lifetime-refresh',min_validity=client.turn_timeout+15))['Authorization']
    third=(await client.headers('e2e-lifetime-reuse',min_validity=client.turn_timeout+15))['Authorization']
    claims=json.loads(base64.urlsafe_b64decode(second.split('.')[1]+'==='))
    checks={'real_hub_issued_twice':len(issued)==2,
            'aged_cache_refreshed':first!=second,
            'fresh_cache_reused':second==third,
            'jwt_covers_turn_plus_margin':claims['exp']-time.time()>client.turn_timeout+15,
            'effective_timeout_is_bounded':30<=client.turn_timeout<=240,
            'audience_unchanged':claims['aud']=='rpg-gm-agents' or claims['aud']==['rpg-gm-agents']}
    print(json.dumps({'checks':checks,'effective_timeout_s':client.turn_timeout,'scope':'rpgplat-test; cache age simulated; real Hub; no turn POST, no LLM, no persistent configuration change'}))
    assert all(checks.values())
asyncio.run(main())
'''


def main():
    command=['docker','exec','rpgplat-test-rpg-table-1','python','-c',PROBE]
    result=subprocess.run(['sg','docker','-c',shlex.join(command)],capture_output=True,text=True)
    try:
        report=json.loads(result.stdout)
    except (ValueError,TypeError):
        report={'checks':{'probe_completed':False},
                'scope':'isolated test Hub; no turn POST or LLM; diagnostic suppressed'}
    report['exit_code']=result.returncode

    out=Path('/home/julieny/rpg-platform-test/e2e/results')/('token-lifetime-'+time.strftime('%Y%m%d-%H%M%S'))
    out.mkdir(parents=True)
    (out/'report.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'report':str(out/'report.json'),'checks':report['checks']},indent=2))
    if result.returncode or not all(report['checks'].values()):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
