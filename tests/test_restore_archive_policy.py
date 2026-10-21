"""Run the actual restore preflight on crafted archives, without Docker or mutations."""
import io
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

SCRIPT=Path(__file__).parents[1]/'scripts/restore.sh'
VALIDATOR='import sys, tarfile\n'+SCRIPT.read_text().split('import sys, tarfile\n',1)[1].split('\nPY\n',1)[0]


def validate(tmp_path, *, uid=1000, gid=2000, mode=0o600, name='state.db', kind=tarfile.REGTYPE):
    archive=tmp_path/'candidate.tar'
    member=tarfile.TarInfo(name);member.uid=uid;member.gid=gid;member.mode=mode;member.type=kind
    member.linkname='state.db'
    with tarfile.open(archive,'w') as output:
        output.addfile(member,io.BytesIO(b'') if kind==tarfile.REGTYPE else None)
    return subprocess.run([sys.executable,'-c',VALIDATOR,str(archive),'1000','2000'],capture_output=True,text=True)


def test_custom_distinct_uid_gid_is_preserved(tmp_path):
    assert validate(tmp_path).returncode == 0


@pytest.mark.parametrize('changes',[
    {'uid':10001},{'gid':10001},{'uid':0},{'gid':0},
    {'mode':0o4600},{'mode':0o2600},{'mode':0o1600},
    {'name':'../escape'},{'name':'/absolute'},
    {'kind':tarfile.SYMTYPE},{'kind':tarfile.LNKTYPE},{'kind':tarfile.FIFOTYPE},
])
def test_unsafe_archive_is_rejected_before_any_restore(tmp_path,changes):
    assert validate(tmp_path,**changes).returncode != 0
