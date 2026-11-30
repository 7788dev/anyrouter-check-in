#!/usr/bin/env python3
"""
AnyRouter.top 自动签到脚本
"""

import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime

if hasattr(sys.stdout, 'reconfigure'):
	sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, 'reconfigure'):
	sys.stderr.reconfigure(line_buffering=True)

import httpx
from cloakbrowser import launch_async
from dotenv import load_dotenv

from utils.browser import (
	BrowserLoginResult,
	has_session_cookie,
	is_logged_in,
	launch_login_context,
	load_browser_login_settings,
	login_with_email_form,
	navigate_login_page,
	prepare_browser_page,
	save_login_screenshot,
	take_pending_screenshots,
	verify_browser_login,
	wait_for_waf_ready,
)
from utils.config import AccountConfig, AppConfig, load_accounts_config
from utils.debug import debug_print, is_debug_enabled
from utils.notify import notify
from utils.proxy import get_playwright_proxy, get_proxy_server

load_dotenv()

BALANCE_HASH_FILE = 'balance_hash.txt'
AUTH_STATE_FILE_ENV = 'CHECKIN_AUTH_STATE_FILE'
DEFAULT_AUTH_STATE_FILE = '.auth_state.json'
REFRESH_COOKIE_NAME = 'new_api_refresh'


def load_balance_hash():
	"""加载余额hash"""
	try:
		if os.path.exists(BALANCE_HASH_FILE):
			with open(BALANCE_HASH_FILE, 'r', encoding='utf-8') as f:
				return f.read().strip()
	except Exception:  # nosec B110
		pass
	return None


def save_balance_hash(balance_hash):
	"""保存余额hash"""
	try:
		with open(BALANCE_HASH_FILE, 'w', encoding='utf-8') as f:
			f.write(balance_hash)
	except Exception as e:
		print(f'Warning: Failed to save balance hash: {e}')


def generate_balance_hash(balances):
	"""生成余额数据的hash"""
	simple_balances = (
		{k: {'quota': v.get('quota'), 'used': v.get('used')} for k, v in balances.items()} if balances else {}
	)
	balance_json = json.dumps(simple_balances, sort_keys=True, separators=(',', ':'))
	return hashlib.sha256(balance_json.encode('utf-8')).hexdigest()[:16]


def parse_cookies(cookies_data):
	"""解析 cookies 数据（支持 dict、Chrome/DevTools 导出的 cookie 数组、以及 Cookie 字符串）"""
	if isinstance(cookies_data, dict):
		return cookies_data

	if isinstance(cookies_data, list):
		return {
			item['name']: item['value']
			for item in cookies_data
			if isinstance(item, dict) and item.get('name') and item.get('value') is not None
		}

	if isinstance(cookies_data, str):
		cookies_dict = {}
		for cookie in cookies_data.split(';'):
			if '=' in cookie:
				key, value = cookie.strip().split('=', 1)
				cookies_dict[key] = value
		return cookies_dict
	return {}


async def get_waf_cookies_with_browser(
	account_name: str,
	login_url: str,
	required_cookies: list[str],
	*,
	use_proxy: bool = False,
):
	"""使用浏览器获取 WAF cookies"""
	print(f'[PROCESSING] {account_name}: Starting browser to get WAF cookies...')

	launch_kwargs: dict = {'headless': True}
	proxy = get_playwright_proxy(use_proxy=use_proxy)
	if proxy:
		launch_kwargs['proxy'] = proxy
	browser = await launch_async(**launch_kwargs)

	try:
		page = await browser.new_page()
		await prepare_browser_page(page)
		print(f'[PROCESSING] {account_name}: Access login page to get initial cookies...')

		await page.goto(login_url, wait_until='domcontentloaded')
		await wait_for_waf_ready(page)

		cookies = await page.context.cookies()

		waf_cookies = {}
		for cookie in cookies:
			cookie_name = cookie.get('name')
			cookie_value = cookie.get('value')
			if cookie_name in required_cookies and cookie_value is not None:
				waf_cookies[cookie_name] = cookie_value

		print(f'[INFO] {account_name}: Got {len(waf_cookies)} WAF cookies')

		missing_cookies = [c for c in required_cookies if c not in waf_cookies]

		if missing_cookies:
			print(f'[FAILED] {account_name}: Missing WAF cookies: {missing_cookies}')
			await browser.close()
			return None

		print(f'[SUCCESS] {account_name}: Successfully got all WAF cookies')
		await browser.close()
		return waf_cookies

	except Exception as e:
		print(f'[FAILED] {account_name}: Error occurred while getting WAF cookies: {e}')
		await browser.close()
		return None


async def login_with_credentials(
	account_name: str,
	provider_config,
	provider_name: str,
	email: str,
	password: str,
) -> BrowserLoginResult | None:
	"""使用邮箱密码通过浏览器登录，返回 cookies 与拦截到的 api user id。"""
	print(f'[PROCESSING] {account_name}: Logging in with email/password...')

	login_url = f'{provider_config.domain}{provider_config.login_path}'
	settings = load_browser_login_settings(
		account_name,
		provider_name,
		persist_profile=provider_config.persist_profile,
	)
	timeout_ms = settings.wait_timeout_ms

	debug_print(
		f'[INFO] {account_name}: Browser profile={settings.profile_dir}, '
		f'persist={settings.persist_profile}, headless={settings.headless}, '
		f'humanize={settings.humanize}, timeout={timeout_ms}ms'
	)

	print(
		f'[INFO] {account_name}: Provider proxy={"enabled" if provider_config.use_proxy else "disabled"} '
		f'({provider_name})'
	)

	try:
		context = await launch_login_context(settings, use_proxy=provider_config.use_proxy)
	except Exception as e:
		print(f'[FAILED] {account_name}: Browser launch failed: {e}')
		return None

	page = None
	try:
		page = await context.new_page()
		await prepare_browser_page(page)
		await navigate_login_page(
			page,
			login_url,
			timeout_ms,
			provider=provider_name,
			account_name=account_name,
		)

		if not await is_logged_in(page):
			if await has_session_cookie(page):
				print(f'[WARN] {account_name}: Stale session cookie on login page, forcing email login')
			await save_login_screenshot(page, provider_name, account_name, 'before-email-login')
			await login_with_email_form(
				page,
				email,
				password,
				timeout_ms,
				provider=provider_name,
				account_name=account_name,
			)
		else:
			print(f'[INFO] {account_name}: Browser profile already logged in')

		console_url = f'{provider_config.domain}/dashboard'
		user_profile = await verify_browser_login(page, console_url, timeout_ms)
		if not user_profile:
			cookies = await context.cookies()
			cookie_names = [c.get('name') for c in cookies if c.get('name')]
			print(f'[FAILED] {account_name}: Login failed - /api/user/self not verified')
			debug_print(f'[INFO] {account_name}: Current URL: {page.url}')
			debug_print(f'[INFO] {account_name}: Got cookies: {cookie_names}')
			await save_login_screenshot(page, provider_name, account_name, 'not-authenticated')
			await context.close()
			return None

		cookies = await context.cookies()
		all_cookies = {
			cookie.get('name'): cookie.get('value') for cookie in cookies if cookie.get('name') and cookie.get('value')
		}
		api_user = str(user_profile['id']) if user_profile.get('id') is not None else None

		success_msg = f'[SUCCESS] {account_name}: Login successful, got {len(all_cookies)} cookies'
		if is_debug_enabled() and api_user:
			success_msg += f', api_user={api_user}'
		print(success_msg)
		await context.close()
		return BrowserLoginResult(cookies=all_cookies, api_user=api_user)

	except Exception as e:
		print(f'[FAILED] {account_name}: Error during login: {e}')
		if page is not None:
			await save_login_screenshot(page, provider_name, account_name, 'login-error')
		await context.close()
		return None


def get_user_info(client, headers, user_info_url: str):
	"""获取用户信息"""
	try:
		response = client.get(user_info_url, headers=headers, timeout=30)

		if response.status_code == 200:
			data = response.json()
			if data.get('success'):
				user_data = data.get('data', {})
				quota = round(user_data.get('quota', 0) / 500000, 2)
				used_quota = round(user_data.get('used_quota', 0) / 500000, 2)
				return {
					'success': True,
					'quota': quota,
					'used_quota': used_quota,
					'display': f':money: Current balance: ${quota}, Used: ${used_quota}',
				}
		detail = ''
		try:
			detail = format_response_error(response.json())
		except (json.JSONDecodeError, ValueError):
			pass
		suffix = f' - {detail}' if detail else ''
		return {'success': False, 'error': f'Failed to get user info: HTTP {response.status_code}{suffix}'}
	except Exception as e:
		return {'success': False, 'error': f'Failed to get user info: {str(e)[:50]}...'}


async def prepare_cookies(account_name: str, provider_config, user_cookies: dict) -> dict | None:
	"""准备请求所需的 cookies（可能包含 WAF cookies）"""
	waf_cookies = {}

	if provider_config.needs_waf_cookies():
		login_url = f'{provider_config.domain}{provider_config.login_path}'
		waf_cookies = await get_waf_cookies_with_browser(
			account_name,
			login_url,
			provider_config.waf_cookie_names,
			use_proxy=provider_config.use_proxy,
		)
		if not waf_cookies:
			print(f'[FAILED] {account_name}: Unable to get WAF cookies')
			return None
	else:
		print(f'[INFO] {account_name}: Bypass WAF not required, using user cookies directly')

	return {**waf_cookies, **user_cookies}


CHECKIN_QUOTA_UNIT = 500000


def get_check_in_stats(client, account_name: str, provider_config, headers: dict, month: str) -> dict | None:
	"""查询当月签到状态（GET {sign_in_path}?month=YYYY-MM），不支持时返回 None"""
	separator = '&' if '?' in provider_config.sign_in_path else '?'
	status_url = f'{provider_config.domain}{provider_config.sign_in_path}{separator}month={month}'
	try:
		response = client.get(status_url, headers=headers, timeout=30)
		if response.status_code != 200:
			debug_print(f'[INFO] {account_name}: Check-in status query returned HTTP {response.status_code}')
			return None
		result = response.json()
	except Exception as e:
		debug_print(f'[INFO] {account_name}: Check-in status query failed - {str(e)[:50]}...')
		return None

	if not isinstance(result, dict) or not result.get('success'):
		return None

	data = result.get('data')
	stats = data.get('stats') if isinstance(data, dict) else None
	return stats if isinstance(stats, dict) else None


def extract_response_message(result) -> str:
	"""提取接口返回的消息文本"""
	if not isinstance(result, dict):
		return ''
	for key in ('message', 'msg', 'message_key', 'error'):
		value = result.get(key)
		if isinstance(value, str) and value.strip():
			return value.strip()
	return ''


def format_response_error(result) -> str:
	"""把新版接口的 code + message 组合成便于日志排查的错误文本"""
	message = extract_response_message(result)
	code = result.get('code') if isinstance(result, dict) else None
	if isinstance(code, str) and code.strip():
		code = code.strip()
		return f'{code}: {message}' if message else code
	return message


def get_auth_state_path() -> str:
	"""获取鉴权状态文件路径"""
	return os.getenv(AUTH_STATE_FILE_ENV, '').strip() or DEFAULT_AUTH_STATE_FILE


def load_auth_state() -> dict:
	"""加载本地缓存的鉴权状态"""
	try:
		with open(get_auth_state_path(), 'r', encoding='utf-8') as f:
			state = json.load(f)
	except (OSError, json.JSONDecodeError):
		return {}
	return state if isinstance(state, dict) else {}


def save_auth_state(state: dict) -> None:
	"""保存本地鉴权状态"""
	try:
		with open(get_auth_state_path(), 'w', encoding='utf-8') as f:
			json.dump(state, f)
	except OSError as e:
		print(f'[WARNING] Failed to save auth state: {e}')


def auth_state_key(provider_config, account_name: str) -> str:
	"""鉴权状态存储键（按 provider + 账号区分）"""
	return f'{provider_config.name}:{account_name}'


def refresh_token_sid(value) -> str:
	"""提取 refresh token 中的 session id（格式 sid.hash）"""
	return value.split('.', 1)[0] if isinstance(value, str) else ''


def apply_stored_refresh_token(cookies: dict, provider_config, account_name: str) -> dict:
	"""如果本地缓存了轮换后的 refresh token，则以缓存为准

	仅当缓存与配置属于同一会话（sid 相同）时才覆盖，避免用户重新登录后
	更新 secret 仍被旧缓存覆盖。
	"""
	entry = load_auth_state().get(auth_state_key(provider_config, account_name))
	stored = entry.get(REFRESH_COOKIE_NAME) if isinstance(entry, dict) else None
	if not isinstance(stored, str) or not stored:
		return cookies

	current = cookies.get(REFRESH_COOKIE_NAME)
	if current and refresh_token_sid(stored) != refresh_token_sid(current):
		return cookies

	if stored != current:
		cookies[REFRESH_COOKIE_NAME] = stored
		print(f'[INFO] {account_name}: Using rotated refresh token from local state')
	return cookies


def get_cookie_value(cookies, name: str) -> str | None:
	"""读取 cookie 值，兼容同名但 path 不同的 Cookie（httpx 会抛出 CookieConflict）"""
	try:
		value = cookies.get(name)
		return value if isinstance(value, str) and value else None
	except Exception:
		matches = [cookie for cookie in getattr(cookies, 'jar', []) if cookie.name == name]
		if not matches:
			return None
		matches.sort(key=lambda cookie: len(cookie.path or ''), reverse=True)
		return matches[0].value or None


def persist_refresh_token(client, provider_config, account_name: str) -> None:
	"""保存 refresh token 轮换后的新值"""
	rotated = get_cookie_value(client.cookies, REFRESH_COOKIE_NAME)
	if not isinstance(rotated, str) or not rotated:
		return

	state = load_auth_state()
	key = auth_state_key(provider_config, account_name)
	entry = state.get(key)
	if not isinstance(entry, dict):
		entry = {}
	if entry.get(REFRESH_COOKIE_NAME) == rotated:
		return

	entry[REFRESH_COOKIE_NAME] = rotated
	state[key] = entry
	save_auth_state(state)
	print(f'[INFO] {account_name}: Stored rotated refresh token')


def refresh_access_token(client, account_name: str, provider_config) -> str | None:
	"""用会话 Cookie 换取短期 Bearer access token（新版本 NewAPI 鉴权）"""
	refresh_url = f'{provider_config.domain}{provider_config.auth_refresh_path}'
	refresh_headers = {
		'Accept': 'application/json, text/plain, */*',
		'Cache-Control': 'no-cache, no-store',
		'Referer': provider_config.domain,
		'Origin': provider_config.domain,
	}

	print(f'[AUTH] {account_name}: Refreshing access token')

	for attempt in range(3):
		try:
			response = client.post(refresh_url, headers=refresh_headers, timeout=30)
		except Exception as e:
			print(f'[FAILED] {account_name}: Token refresh failed - {str(e)[:50]}...')
			return None

		# 409 为并发刷新竞争（AUTH_REFRESH_RACE），短暂等待后重试
		if response.status_code == 409 and attempt < 2:
			time.sleep(0.3 * (attempt + 1))
			continue

		if response.status_code != 200:
			detail = ''
			try:
				result = response.json()
				detail = format_response_error(result)
			except json.JSONDecodeError:
				detail = response.text[:100]
			print(f'[FAILED] {account_name}: Token refresh failed - HTTP {response.status_code} {detail}'.rstrip())
			return None

		try:
			result = response.json()
		except json.JSONDecodeError:
			print(f'[FAILED] {account_name}: Token refresh failed - Invalid response format')
			return None

		data = result.get('data') if isinstance(result, dict) else None
		token = data.get('access_token') if isinstance(data, dict) else None
		if not isinstance(token, str) or not token:
			message = extract_response_message(result) or 'access_token missing'
			print(f'[FAILED] {account_name}: Token refresh failed - {message}')
			return None

		expires_at = data.get('access_expires_at')
		if isinstance(expires_at, (int, float)) and expires_at > 0:
			remaining = max(0, int(expires_at - time.time()))
			debug_print(f'[INFO] {account_name}: Access token valid for {remaining}s')
		persist_refresh_token(client, provider_config, account_name)
		return token

	return None


def execute_check_in(client, account_name: str, provider_config, headers: dict):
	"""执行签到请求"""
	month = datetime.now().strftime('%Y-%m')
	stats = get_check_in_stats(client, account_name, provider_config, headers, month)
	if stats and stats.get('checked_in_today'):
		print(f'[SUCCESS] {account_name}: Already checked in today')
		return True

	print(f'[NETWORK] {account_name}: Executing check-in')

	checkin_headers = headers.copy()
	checkin_headers.update({'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'})

	sign_in_url = f'{provider_config.domain}{provider_config.sign_in_path}'
	response = client.post(sign_in_url, headers=checkin_headers, timeout=30)

	print(f'[RESPONSE] {account_name}: Response status code {response.status_code}')

	try:
		result = response.json()
	except json.JSONDecodeError:
		result = None

	already_checked_keywords = [
		'已经签到',
		'已签到',
		'重复签到',
		'already checked',
		'already signed',
		'checked in today',
	]

	if response.status_code == 200 and isinstance(result, dict):
		if result.get('ret') == 1 or result.get('code') == 0 or result.get('success'):
			data = result.get('data')
			quota_awarded = data.get('quota_awarded') if isinstance(data, dict) else None
			if quota_awarded:
				print(
					f'[SUCCESS] {account_name}: Check-in successful! Awarded ${quota_awarded / CHECKIN_QUOTA_UNIT:.2f}'
				)
			else:
				print(f'[SUCCESS] {account_name}: Check-in successful!')
			return True

	error_msg = extract_response_message(result)
	if any(keyword in error_msg.lower() for keyword in already_checked_keywords):
		print(f'[SUCCESS] {account_name}: Already checked in today')
		return True

	if response.status_code == 200 and result is None:
		normalized_text = response.text.replace(' ', '').lower()
		if '"success":true' in normalized_text:
			print(f'[SUCCESS] {account_name}: Check-in successful!')
			return True
		print(f'[FAILED] {account_name}: Check-in failed - Invalid response format')
		return False

	if response.status_code == 200:
		print(f'[FAILED] {account_name}: Check-in failed - {error_msg or "Unknown error"}')
	else:
		print(f'[FAILED] {account_name}: Check-in failed - HTTP {response.status_code}')
	return False


def format_check_in_notification(detail: dict) -> str:
	"""格式化签到通知消息"""
	lines = [
		f'[CHECK-IN] {detail["name"]}',
		'  ━━━━━━━━━━━━━━━━━━━━',
		'  签到前',
		f'     余额: ${detail["before_quota"]:.2f}  |  累计消耗: ${detail["before_used"]:.2f}',
		'  签到后',
		f'     余额: ${detail["after_quota"]:.2f}  |  累计消耗: ${detail["after_used"]:.2f}',
	]

	has_reward = detail['check_in_reward'] != 0
	has_usage = detail['usage_increase'] != 0

	if has_reward or has_usage:
		lines.append('  ━━━━━━━━━━━━━━━━━━━━')

		if not has_reward and has_usage:
			lines.append('  今日已签到（期间有使用）')

		if has_reward:
			lines.append(f'  签到获得: +${detail["check_in_reward"]:.2f}')

		if has_usage:
			lines.append(f'  期间消耗: ${detail["usage_increase"]:.2f}')

		if detail['balance_change'] != 0:
			change_symbol = '+' if detail['balance_change'] > 0 else ''
			lines.append(f'  余额变化: {change_symbol}${detail["balance_change"]:.2f}')
	else:
		lines.extend(['  ━━━━━━━━━━━━━━━━━━━━', '  今日已签到，无变化'])

	return '\n'.join(lines)


async def check_in_account(account: AccountConfig, account_index: int, app_config: AppConfig):
	"""为单个账号执行签到操作"""
	account_name = account.get_display_name(account_index)
	print(f'\n[PROCESSING] Starting to process {account_name}')

	provider_config = app_config.get_provider(account.provider)
	if not provider_config:
		print(f'[FAILED] {account_name}: Provider "{account.provider}" not found in configuration')
		return False, None, None

	print(f'[INFO] {account_name}: Using provider "{account.provider}" ({provider_config.domain})')

	# 账号级个人访问令牌优先，直接使用 Bearer，不需要刷新 Cookie
	all_cookies = None
	resolved_api_user: str | None = None
	auth_method = None
	access_token_override = account.access_token.strip() if account.has_access_token() else None
	if access_token_override:
		print(f'[INFO] {account_name}: Using personal access token (PAT)')
		all_cookies = await prepare_cookies(account_name, provider_config, parse_cookies(account.cookies))
		auth_method = 'access token'
	elif account.has_login_credentials():
		print(f'[INFO] {account_name}: Attempting email/password login...')
		assert account.email is not None and account.password is not None
		login_result = await login_with_credentials(
			account_name,
			provider_config,
			account.provider,
			account.email,
			account.password,
		)
		if login_result:
			all_cookies = login_result.cookies
			resolved_api_user = login_result.api_user
			auth_method = 'email/password'
		else:
			print(f'[FAILED] {account_name}: Email/password login failed, will not use stale session cookies')
			return False, None, None
	else:
		user_cookies = parse_cookies(account.cookies)
		if not user_cookies:
			print(f'[FAILED] {account_name}: Invalid configuration format')
			return False, None, None
		all_cookies = await prepare_cookies(account_name, provider_config, user_cookies)
		auth_method = 'session cookies'

	if all_cookies is None:
		return False, None, None

	print(f'[AUTH] {account_name}: Using auth method -> {auth_method}')

	return run_check_in_requests(
		all_cookies,
		account,
		account_name,
		provider_config,
		api_user_override=resolved_api_user,
		access_token_override=access_token_override,
		use_proxy=provider_config.use_proxy,
	)


def run_check_in_requests(
	all_cookies: dict,
	account: AccountConfig,
	account_name: str,
	provider_config,
	*,
	api_user_override: str | None = None,
	access_token_override: str | None = None,
	use_proxy: bool = False,
) -> tuple[bool, dict | None, dict | None]:
	"""执行 HTTP 签到请求（同步，避免在 async 上下文中使用阻塞 httpx）。"""
	try:
		client_kwargs: dict = {'http2': True, 'timeout': 30.0}
		proxy_url = get_proxy_server(use_proxy=use_proxy)
		if proxy_url:
			client_kwargs['proxy'] = proxy_url
			if is_debug_enabled():
				print(f'[INFO] {account_name}: HTTP client proxy enabled: {proxy_url}')
			else:
				print(f'[INFO] {account_name}: HTTP client proxy enabled')
		elif use_proxy:
			print(f'[WARN] {account_name}: Provider requires proxy but CHECKIN_PROXY_URL is not set')

		with httpx.Client(**client_kwargs) as client:
			cookies = dict(all_cookies)
			if provider_config.needs_bearer_token() and not access_token_override:
				cookies = apply_stored_refresh_token(cookies, provider_config, account_name)
				if not cookies.get(REFRESH_COOKIE_NAME):
					print(
						f'[WARN] {account_name}: Missing {REFRESH_COOKIE_NAME} cookie; the legacy session cookie '
						'is no longer accepted by AnyRouter v1.0.0-rc.52+. Re-login in the browser and export '
						f'{REFRESH_COOKIE_NAME} (HttpOnly, Path=/api/user/auth).'
					)
			client.cookies.update(cookies)

			headers = {
				'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
				'Accept': 'application/json, text/plain, */*',
				'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
				'Accept-Encoding': 'gzip, deflate, br, zstd',
				'Referer': provider_config.domain,
				'Origin': provider_config.domain,
				'Connection': 'keep-alive',
				'Sec-Fetch-Dest': 'empty',
				'Sec-Fetch-Mode': 'cors',
				'Sec-Fetch-Site': 'same-origin',
			}

			if access_token_override:
				headers['Authorization'] = f'Bearer {access_token_override}'
			elif provider_config.needs_bearer_token():
				access_token = refresh_access_token(client, account_name, provider_config)
				if not access_token:
					return False, None, None
				headers['Authorization'] = f'Bearer {access_token}'
			else:
				api_user = api_user_override or account.api_user
				if api_user:
					headers[provider_config.api_user_key] = api_user

			user_info_url = f'{provider_config.domain}{provider_config.user_info_path}'
			user_info_before = get_user_info(client, headers, user_info_url)
			if user_info_before and user_info_before.get('success'):
				print(user_info_before['display'])
			elif user_info_before:
				print(user_info_before.get('error', 'Unknown error'))

			if provider_config.needs_manual_check_in():
				success = execute_check_in(client, account_name, provider_config, headers)
				user_info_after = get_user_info(client, headers, user_info_url)
				return success, user_info_before, user_info_after

			user_info_after = get_user_info(client, headers, user_info_url)
			if user_info_after and user_info_after.get('success'):
				print(f'[INFO] {account_name}: Check-in completed automatically (triggered by user info request)')
				return True, user_info_before, user_info_after
			error = user_info_after.get('error', 'Unknown error') if user_info_after else 'Unknown error'
			print(f'[FAILED] {account_name}: Auto check-in failed - {error}')
			return False, user_info_before, user_info_after

	except Exception as e:
		print(f'[FAILED] {account_name}: Error occurred during check-in process - {str(e)[:50]}...')
		return False, None, None


async def main():
	"""主函数"""
	if is_debug_enabled():
		print('[INFO] DEBUG_MODE enabled')
		proxy_server = os.getenv('CHECKIN_PROXY_URL', '').strip()
		if proxy_server:
			print(f'[INFO] Proxy endpoint available: {proxy_server} (enabled per provider use_proxy)')
		else:
			print('[INFO] CHECKIN_PROXY_URL not set; providers with use_proxy=true will run without proxy')
	else:
		print('[INFO] Debug mode disabled (set DEBUG_MODE=true to enable screenshots and verbose logs)')

	print('[SYSTEM] AnyRouter.top multi-account auto check-in script started')
	print(f'[TIME] Execution time: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')

	app_config = AppConfig.load_from_env()
	print(f'[INFO] Loaded {len(app_config.providers)} provider configuration(s)')
	if is_debug_enabled():
		for provider_name, provider in sorted(app_config.providers.items()):
			print(f'[INFO] Provider "{provider_name}": use_proxy={provider.use_proxy}')

	accounts = load_accounts_config()
	if not accounts:
		error_msg = '[FAILED] Unable to load account configuration, program exits'
		print(error_msg)
		notify.push_message('AnyRouter Check-in Alert', error_msg, msg_type='text')
		sys.exit(1)

	print(f'[INFO] Found {len(accounts)} account configurations')

	last_balance_hash = load_balance_hash()

	success_count = 0
	total_count = len(accounts)
	notification_content = []
	current_balances = {}
	account_check_in_details = {}
	need_notify = False
	balance_changed = False

	for i, account in enumerate(accounts):
		account_key = f'account_{i + 1}'
		try:
			success, user_info_before, user_info_after = await check_in_account(account, i, app_config)
			if success:
				success_count += 1

			should_notify_this_account = False

			if not success:
				should_notify_this_account = True
				need_notify = True
				account_name = account.get_display_name(i)
				print(f'[NOTIFY] {account_name} failed, will send notification')

			if user_info_after and user_info_after.get('success'):
				current_quota = user_info_after['quota']
				current_used = user_info_after['used_quota']
				current_balances[account_key] = {'quota': current_quota, 'used': current_used}

				if user_info_before and user_info_before.get('success'):
					before_quota = user_info_before['quota']
					before_used = user_info_before['used_quota']
					after_quota = user_info_after['quota']
					after_used = user_info_after['used_quota']

					total_before = before_quota + before_used
					total_after = after_quota + after_used

					check_in_reward = total_after - total_before
					usage_increase = after_used - before_used
					balance_change = after_quota - before_quota

					account_check_in_details[account_key] = {
						'name': account.get_display_name(i),
						'before_quota': before_quota,
						'before_used': before_used,
						'after_quota': after_quota,
						'after_used': after_used,
						'check_in_reward': check_in_reward,
						'usage_increase': usage_increase,
						'balance_change': balance_change,
						'success': success,
					}

			if should_notify_this_account:
				account_name = account.get_display_name(i)
				status = '[SUCCESS]' if success else '[FAIL]'
				account_result = f'{status} {account_name}'
				if user_info_after and user_info_after.get('success'):
					account_result += f'\n{user_info_after["display"]}'
				elif user_info_after:
					account_result += f'\n{user_info_after.get("error", "Unknown error")}'
				notification_content.append(account_result)

		except Exception as e:
			account_name = account.get_display_name(i)
			print(f'[FAILED] {account_name} processing exception: {e}')
			need_notify = True
			notification_content.append(f'[FAIL] {account_name} exception: {str(e)[:50]}...')

	current_balance_hash = generate_balance_hash(current_balances) if current_balances else None
	if current_balance_hash:
		if last_balance_hash is None:
			balance_changed = True
			need_notify = True
			print('[NOTIFY] First run detected, will send notification with current balances')
		elif current_balance_hash != last_balance_hash:
			balance_changed = True
			need_notify = True
			print('[NOTIFY] Balance changes detected, will send notification')
		else:
			print('[INFO] No balance changes detected')

	if balance_changed:
		for i, account in enumerate(accounts):
			account_key = f'account_{i + 1}'
			if account_key in account_check_in_details:
				detail = account_check_in_details[account_key]
				account_name = detail['name']
				account_result = format_check_in_notification(detail)
				if not any(account_name in item for item in notification_content):
					notification_content.append(account_result)

	if current_balance_hash:
		save_balance_hash(current_balance_hash)

	if need_notify and notification_content:
		summary = [
			'[STATS] Check-in result statistics:',
			f'[SUCCESS] Success: {success_count}/{total_count}',
			f'[FAIL] Failed: {total_count - success_count}/{total_count}',
		]

		if success_count == total_count:
			summary.append('[SUCCESS] All accounts check-in successful!')
		elif success_count > 0:
			summary.append('[WARN] Some accounts check-in successful')
		else:
			summary.append('[ERROR] All accounts check-in failed')

		time_info = f'[TIME] Execution time: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}'

		notify_content = '\n\n'.join([time_info, '\n'.join(notification_content), '\n'.join(summary)])
		screenshot_paths = take_pending_screenshots() if is_debug_enabled() else []
		if screenshot_paths:
			github_run_id = os.getenv('GITHUB_RUN_ID', '').strip()
			github_repo = os.getenv('GITHUB_REPOSITORY', '').strip()
			screenshot_hint = f'[SCREENSHOT] {len(screenshot_paths)} debug screenshot(s) saved'
			if github_run_id and github_repo:
				run_url = f'https://github.com/{github_repo}/actions/runs/{github_run_id}'
				screenshot_hint += f'. Download artifact `checkin-screenshots-{github_run_id}` from: {run_url}'
			else:
				screenshot_hint += ' to `checkin_screenshots/`'
			notify_content += f'\n\n{screenshot_hint}'

		print(notify_content)
		notify.push_message('AnyRouter Check-in Alert', notify_content, msg_type='text')
		print('[NOTIFY] Notification sent due to failures or balance changes')
	else:
		print('[INFO] All accounts successful and no balance changes detected, notification skipped')

	sys.exit(0 if success_count > 0 else 1)


def run_main():
	"""运行主函数的包装函数"""
	try:
		asyncio.run(main())
	except KeyboardInterrupt:
		print('\n[WARNING] Program interrupted by user')
		sys.exit(1)
	except Exception as e:
		print(f'\n[FAILED] Error occurred during program execution: {e}')
		sys.exit(1)


if __name__ == '__main__':
	run_main()
