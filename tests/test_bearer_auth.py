import json
import time

import httpx
import pytest

import checkin
from checkin import (
	apply_stored_refresh_token,
	format_response_error,
	get_cookie_value,
	persist_refresh_token,
	refresh_access_token,
	run_check_in_requests,
)
from utils.config import AccountConfig, ProviderConfig


class FakeResponse:
	def __init__(self, status_code=200, payload=None):
		self.status_code = status_code
		self._payload = payload

	@property
	def text(self):
		return json.dumps(self._payload) if self._payload is not None else ''

	def json(self):
		if self._payload is None:
			raise json.JSONDecodeError('Expecting value', '', 0)
		return self._payload


class FakeCookies:
	def update(self, cookies):
		pass

	def get(self, name, default=None):
		return default


class FakeClient:
	def __init__(self, post_responses):
		self._post_responses = list(post_responses)
		self.post_calls = []
		self.cookies = FakeCookies()

	def post(self, url, headers=None, timeout=None):
		self.post_calls.append((url, headers))
		return self._post_responses.pop(0)


def make_provider():
	return ProviderConfig(
		name='anyrouter',
		domain='https://anyrouter.top',
		sign_in_path='/api/user/checkin',
		auth_mode='bearer_refresh',
		auth_refresh_path='/api/user/auth/refresh',
	)


def test_format_response_error_includes_new_api_code():
	assert (
		format_response_error({'code': 'AUTH_SESSION_REVOKED', 'message': 'Unauthorized'})
		== 'AUTH_SESSION_REVOKED: Unauthorized'
	)


def test_get_cookie_value_prefers_most_specific_path():
	cookies = httpx.Cookies()
	cookies.set('new_api_refresh', 'old-token', domain='anyrouter.top', path='/')
	cookies.set('new_api_refresh', 'rotated-token', domain='anyrouter.top', path='/api/user/auth')

	assert get_cookie_value(cookies, 'new_api_refresh') == 'rotated-token'


def test_refresh_access_token_returns_token_from_refresh_response():
	expires_at = int(time.time()) + 300
	client = FakeClient(
		[
			FakeResponse(
				200,
				{
					'success': True,
					'data': {'access_token': 'token-abc', 'access_expires_at': expires_at},
				},
			)
		]
	)

	assert refresh_access_token(client, 'Account 1', make_provider()) == 'token-abc'
	assert client.post_calls[0][0] == 'https://anyrouter.top/api/user/auth/refresh'


def test_refresh_access_token_retries_on_conflict():
	client = FakeClient(
		[
			FakeResponse(409, {'success': False, 'code': 'AUTH_REFRESH_RACE'}),
			FakeResponse(200, {'success': True, 'data': {'access_token': 'token-retry'}}),
		]
	)

	assert refresh_access_token(client, 'Account 1', make_provider()) == 'token-retry'
	assert len(client.post_calls) == 2


def test_refresh_access_token_returns_none_on_unauthorized():
	client = FakeClient([FakeResponse(401, {'success': False, 'message': 'Session expired'})])

	assert refresh_access_token(client, 'Account 1', make_provider()) is None


def test_refresh_access_token_returns_none_when_token_missing():
	client = FakeClient([FakeResponse(200, {'success': True, 'data': {}})])

	assert refresh_access_token(client, 'Account 1', make_provider()) is None


def test_run_check_in_requests_sends_bearer_token(monkeypatch, tmp_path):
	recorded = {}

	monkeypatch.setenv('CHECKIN_AUTH_STATE_FILE', str(tmp_path / 'auth_state.json'))

	class FakeCookies:
		def update(self, cookies):
			recorded['cookies'] = cookies

		def get(self, name, default=None):
			return default

	class FakeHttpClient:
		def __init__(self, **kwargs):
			self.cookies = FakeCookies()

		def __enter__(self):
			return self

		def __exit__(self, *args):
			return False

		def post(self, url, headers=None, timeout=None):
			if url.endswith('/api/user/auth/refresh'):
				return FakeResponse(200, {'success': True, 'data': {'access_token': 'bearer-token'}})
			recorded['checkin_headers'] = headers
			return FakeResponse(
				200,
				{'success': True, 'data': {'checkin_date': '2026-11-30', 'quota_awarded': 25000000}},
			)

		def get(self, url, headers=None, timeout=None):
			recorded.setdefault('get_headers', []).append(headers)
			if 'month=' in url:
				return FakeResponse(404, {'success': False})
			return FakeResponse(200, {'success': True, 'data': {'quota': 50000000, 'used_quota': 0}})

	monkeypatch.setattr(checkin.httpx, 'Client', lambda **kwargs: FakeHttpClient())
	monkeypatch.setattr(checkin, 'get_proxy_server', lambda use_proxy=False: None)

	account = AccountConfig(cookies={'session': 'session-value'}, api_user='94570')
	success, user_info_before, user_info_after = run_check_in_requests(
		{'session': 'session-value'},
		account,
		'Account 1',
		make_provider(),
	)

	assert success is True
	for headers in recorded['get_headers']:
		assert headers['Authorization'] == 'Bearer bearer-token'
		assert 'new-api-user' not in headers
	assert recorded['checkin_headers']['Authorization'] == 'Bearer bearer-token'
	assert user_info_before['success'] is True
	assert user_info_after['success'] is True
	assert pytest.approx(user_info_after['quota']) == 100.0


def test_run_check_in_requests_uses_pat_without_refresh(monkeypatch):
	recorded = {'posts': [], 'headers': []}

	class FakeCookies:
		def update(self, cookies):
			recorded['cookies'] = cookies

		def get(self, name, default=None):
			return default

	class FakeHttpClient:
		def __init__(self, **kwargs):
			self.cookies = FakeCookies()

		def __enter__(self):
			return self

		def __exit__(self, *args):
			return False

		def post(self, url, headers=None, timeout=None):
			recorded['posts'].append(url)
			return FakeResponse(
				200,
				{'success': True, 'data': {'checkin_date': '2026-11-30', 'quota_awarded': 25000000}},
			)

		def get(self, url, headers=None, timeout=None):
			recorded['headers'].append(headers)
			if 'month=' in url:
				return FakeResponse(404, {'success': False})
			return FakeResponse(200, {'success': True, 'data': {'quota': 50000000, 'used_quota': 0}})

	monkeypatch.setattr(checkin.httpx, 'Client', lambda **kwargs: FakeHttpClient())
	monkeypatch.setattr(checkin, 'get_proxy_server', lambda use_proxy=False: None)

	account = AccountConfig(cookies=None, access_token='nap_test')
	success, _, _ = run_check_in_requests(
		{},
		account,
		'Account 1',
		make_provider(),
		access_token_override=account.access_token,
	)

	assert success is True
	assert all('auth/refresh' not in url for url in recorded['posts'])
	assert all(headers['Authorization'] == 'Bearer nap_test' for headers in recorded['headers'])


def test_persist_and_apply_rotated_refresh_token(monkeypatch, tmp_path):
	monkeypatch.setenv('CHECKIN_AUTH_STATE_FILE', str(tmp_path / 'auth_state.json'))
	provider = make_provider()

	class FakeCookies:
		def get(self, name, default=None):
			return 'sid-1.rotated-hash' if name == 'new_api_refresh' else default

	class FakeClient:
		cookies = FakeCookies()

	persist_refresh_token(FakeClient(), provider, 'Account 1')

	cookies = apply_stored_refresh_token({'new_api_refresh': 'sid-1.old-hash'}, provider, 'Account 1')
	assert cookies['new_api_refresh'] == 'sid-1.rotated-hash'


def test_apply_stored_refresh_token_ignores_other_session(monkeypatch, tmp_path):
	monkeypatch.setenv('CHECKIN_AUTH_STATE_FILE', str(tmp_path / 'auth_state.json'))
	provider = make_provider()

	class FakeCookies:
		def get(self, name, default=None):
			return 'sid-1.rotated-hash' if name == 'new_api_refresh' else default

	class FakeClient:
		cookies = FakeCookies()

	persist_refresh_token(FakeClient(), provider, 'Account 1')

	cookies = apply_stored_refresh_token({'new_api_refresh': 'sid-2.new-login-hash'}, provider, 'Account 1')
	assert cookies['new_api_refresh'] == 'sid-2.new-login-hash'
