import json

from checkin import execute_check_in
from utils.config import ProviderConfig


class FakeResponse:
	def __init__(self, status_code=200, payload=None, text=''):
		self.status_code = status_code
		self._payload = payload
		self._text = text

	@property
	def text(self):
		if self._text:
			return self._text
		return json.dumps(self._payload) if self._payload is not None else ''

	def json(self):
		if self._payload is None:
			raise json.JSONDecodeError('Expecting value', self._text or '', 0)
		return self._payload


class FakeClient:
	def __init__(self, *, get_response=None, post_response=None):
		self._get_response = get_response or FakeResponse(404, {'success': False})
		self._post_response = post_response
		self.get_calls = []
		self.post_calls = []

	def get(self, url, headers=None, timeout=None):
		self.get_calls.append(url)
		return self._get_response

	def post(self, url, headers=None, timeout=None):
		self.post_calls.append(url)
		return self._post_response


def make_provider():
	return ProviderConfig(name='anyrouter', domain='https://anyrouter.top', sign_in_path='/api/user/checkin')


def test_execute_check_in_posts_new_endpoint_and_reports_award(capsys):
	client = FakeClient(
		post_response=FakeResponse(
			200,
			{
				'data': {'checkin_date': '2026-11-30', 'quota_awarded': 25000000},
				'message': 'Check-in successful',
				'message_key': 'Check-in successful',
				'success': True,
			},
		),
	)

	assert execute_check_in(client, 'Account 1', make_provider(), {}) is True
	assert client.post_calls == ['https://anyrouter.top/api/user/checkin']
	assert 'https://anyrouter.top/api/user/checkin?month=' in client.get_calls[0]
	assert 'Awarded $50.00' in capsys.readouterr().out


def test_execute_check_in_skips_post_when_already_checked_today(capsys):
	client = FakeClient(
		get_response=FakeResponse(
			200,
			{'data': {'stats': {'checked_in_today': True}}, 'success': True},
		),
	)

	assert execute_check_in(client, 'Account 1', make_provider(), {}) is True
	assert client.post_calls == []
	assert 'Already checked in today' in capsys.readouterr().out


def test_execute_check_in_treats_already_checked_message_as_success():
	client = FakeClient(
		post_response=FakeResponse(200, {'success': False, 'message': '今天已经签到过了'}),
	)

	assert execute_check_in(client, 'Account 1', make_provider(), {}) is True


def test_execute_check_in_accepts_non_json_success_body():
	client = FakeClient(post_response=FakeResponse(200, text='{"success": true}'))

	assert execute_check_in(client, 'Account 1', make_provider(), {}) is True


def test_execute_check_in_returns_false_on_failure():
	client = FakeClient(
		post_response=FakeResponse(500, {'success': False, 'message': 'internal error'}),
	)

	assert execute_check_in(client, 'Account 1', make_provider(), {}) is False
