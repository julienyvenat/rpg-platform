import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('env_value', Path(__file__).parents[1]/'scripts/env-value.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_compose_env_files_override_dotenv_in_order_and_process_wins(tmp_path):
    (tmp_path/'.env').write_text('MEDIA_UID=1000\n')
    (tmp_path/'.env.production').write_text('MEDIA_UID=2000\n')
    (tmp_path/'override.env').write_text('MEDIA_UID="3000" # public config\n')
    assert module.read_value(tmp_path,'MEDIA_UID',{}) == '1000'
    files={'COMPOSE_ENV_FILES':'.env.production,override.env'}
    assert module.read_value(tmp_path,'MEDIA_UID',files) == '3000'
    assert module.read_value(tmp_path,'MEDIA_UID',{**files,'MEDIA_UID':'4000'}) == '4000'
    assert module.read_value(tmp_path,'MEDIA_UID',{**files,'MEDIA_UID':''}) == ''


def test_public_recipient_is_literal_and_not_executed(tmp_path):
    marker=tmp_path/'must-not-exist'
    value=f'$(touch {marker})'
    (tmp_path/'.env').write_text(f'BACKUP_AGE_RECIPIENT={value}\n')
    assert module.read_value(tmp_path,'BACKUP_AGE_RECIPIENT',{}) == value
    assert not marker.exists()


def test_missing_explicit_file_fails_instead_of_reading_other_configuration(tmp_path):
    (tmp_path/'.env').write_text('MEDIA_UID=1000\n')
    with pytest.raises(FileNotFoundError):
        module.read_value(tmp_path,'MEDIA_UID',{'COMPOSE_ENV_FILES':'missing.env'})
