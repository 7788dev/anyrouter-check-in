import json

from checkin import parse_cookies
from utils.config import load_accounts_config


def test_parse_cookies_accepts_devtools_cookie_array():
	cookies = [
		{'name': 'new_api_refresh', 'value': 'sid.secret', 'domain': 'anyrouter.top', 'path': '/api/user/auth'},
		{'name': 'new_api_has_session', 'value': '1', 'domain': 'anyrouter.top', 'path': '/'},
	]

	assert parse_cookies(cookies) == {'new_api_refresh': 'sid.secret', 'new_api_has_session': '1'}


def test_cookie_only_account_can_omit_api_user(monkeypatch):
	monkeypatch.setenv(
		'ANYROUTER_ACCOUNTS',
		json.dumps([{'cookies': {'new_api_refresh': 'sid.secret'}, 'name': 'main'}]),
	)

	accounts = load_accounts_config()

	assert accounts is not None
	assert len(accounts) == 1
	assert accounts[0].api_user is None
	assert accounts[0].cookies == {'new_api_refresh': 'sid.secret'}


def test_access_token_only_account_is_supported(monkeypatch):
	monkeypatch.setenv(
		'ANYROUTER_ACCOUNTS',
		json.dumps([{'name': 'pat-account', 'access_token': 'nap_test_token'}]),
	)

	accounts = load_accounts_config()

	assert accounts is not None
	assert len(accounts) == 1
	assert accounts[0].has_access_token() is True
	assert accounts[0].api_user is None


def test_account_without_cookies_or_password_is_rejected(monkeypatch):
	monkeypatch.setenv('ANYROUTER_ACCOUNTS', json.dumps([{'name': 'broken'}]))

	assert load_accounts_config() is None
