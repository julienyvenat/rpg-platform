#!/usr/bin/env python3
"""Encrypted backup/restore rehearsal of rpgplat-test ONLY.

Stops and restores isolated test applications. Requires current backup/restore
scripts in the sibling test root. No production data or private production key.
Run after the game recipe: python3 e2e/backup_rehearsal.py.
"""
import hashlib,json,os,shlex,shutil,subprocess,tempfile,time,io,tarfile
from pathlib import Path
from logical_snapshot import snapshot_database
ROOT=Path('/home/julieny/rpg-platform-test')
PROJECT='rpgplat-test'
APPS=['rpg-table','rpg-gm-agents','rpg-characters','rpg-codex','rpg-media','rpg-hub','rpg-rules']
DBS=['hub','table','codex','media','characters','gm_agents']
VOLS=['hub_data','media_data','characters_data','codex_data','gm_agents_data','table_data']
def run(args,**kw):
 return subprocess.check_output(args,**kw)
def docker(*args):
 return run(['sg','docker','-c',shlex.join(['docker',*args])])
def production():
 ids=docker('ps','-aq','--filter','label=com.docker.compose.project=rpgplat').decode().split()
 return {i:docker('inspect','--format','{{.State.StartedAt}}',i).decode().strip() for i in ids}
def snapshots():
 result={}
 pg=PROJECT+'-rpg-postgres-1'
 for db in DBS:
  result['db/'+db]=snapshot_database(db)
 for v in VOLS:
  image=docker('inspect','--format','{{.Config.Image}}',pg).decode().strip()
  raw=docker('run','--rm','--network','none','--read-only','--cap-drop','ALL','--cap-add','DAC_READ_SEARCH','--cap-add','DAC_OVERRIDE','--entrypoint','tar','-v',PROJECT+'_'+v+':/v:ro',image,'-C','/v','--numeric-owner','-cf','-','.')
  records=[]
  with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
   for member in archive:
    content=archive.extractfile(member).read() if member.isfile() else b''
    records.append((member.name,member.type.decode(),member.mode,member.uid,member.gid,member.mtime,hashlib.sha256(content).hexdigest()))
  if not records:raise RuntimeError('empty archive cannot prove a volume snapshot')
  result['volume/'+v]=hashlib.sha256(json.dumps(sorted(records)).encode()).hexdigest()
 return result
def main():
 global OUT, DEST, KEYDIR, IDENT, report
 OUT=ROOT/'e2e/results'/('backup-'+time.strftime('%Y%m%d-%H%M%S'));OUT.mkdir(parents=True)
 DEST=ROOT/'backups'/OUT.name
 KEYDIR=Path(tempfile.mkdtemp(prefix='rpg-test-backup-key-'));os.chmod(KEYDIR,0o700)
 IDENT=KEYDIR/'identity.txt'
 report={'scope':'rpgplat-test only; ephemeral fixture key; no production data','checks':{},
         'comparison':'DB: sorted JSON rows per table and sequence states; volumes: file bytes, names, types, modes, UID/GID, mtime'}
 prod_before=production();success=False
 try:
  with open(OUT/'keygen.log','wb') as log:
   run(['/home/julieny/go/bin/age-keygen','-o',str(IDENT)],stderr=log)
  os.chmod(IDENT,0o600)
  pub=run(['/home/julieny/go/bin/age-keygen','-y',str(IDENT)]).decode().strip()
  print('Stopping only isolated test applications',flush=True)
  docker('stop',*[PROJECT+'-'+a+'-1' for a in APPS])
  before=snapshots();report['before']=before
  env={**os.environ,'BACKUP_AGE_RECIPIENT':pub}
  for command,logname in ((['backup',str(DEST)],'backup.log'),(['restore',str(DEST),'--yes','--identity',str(IDENT)],'restore.log')):
   with open(OUT/logname,'wb') as log:
    subprocess.run(['scripts/platform.sh','--local','-p',PROJECT,*command],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
   print(command[0]+' completed',flush=True)
  after=snapshots();report['after']=after
  report['checks']['all_six_databases_and_six_volumes_identical']=before==after
  report['checks']['encrypted_files_only']=all(p.suffix=='.age' for p in DEST.glob('*/*'))
  report['checks']['production_containers_not_restarted']=prod_before==production()
  report['manifest']=(DEST/'MANIFEST').read_text();report['checksums']=(DEST/'SHA256SUMS').read_text()
  success=all(report['checks'].values())
 finally:
  print('Restarting isolated test applications',flush=True)
  docker('start',*[PROJECT+'-'+a+'-1' for a in reversed(APPS)])
  for _ in range(60):
   states={a:docker('inspect','--format','{{.State.Health.Status}}',PROJECT+'-'+a+'-1').decode().strip() for a in APPS}
   if all(x=='healthy' for x in states.values()):break
   time.sleep(5)
  report['checks']['test_services_healthy_after_restart']=all(x=='healthy' for x in states.values())
  report['health']=states
  success = success and report['checks']['test_services_healthy_after_restart']
  if success:
   shutil.rmtree(KEYDIR)
   shutil.rmtree(DEST)
   report['fixture_cleanup']='Ephemeral private identity and test ciphertext removed after successful verification; not a production backup.'
  else:
   report['fixture_recovery_paths']={'identity':str(IDENT),'backup':str(DEST)}
  (OUT/'report.json').write_text(json.dumps(report,indent=2))
  print(json.dumps({'report':str(OUT/'report.json'),'checks':report['checks']},indent=2),flush=True)
 if not success or not report['checks']['test_services_healthy_after_restart']:raise SystemExit(1)

if __name__ == '__main__':
 main()
