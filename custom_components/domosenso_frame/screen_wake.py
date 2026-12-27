"""One-way wake notification for a sleeping, paired Android display."""
import asyncio

from .home_status_agent_transport import (
    AgentSessions, DeviceBinding, DOMAIN, can_mint, secure_channel,
)

ROUTE = '/api/domosenso_frame/screen_wake'
HEADER = 'X-DomoSenso-Screen'
REGISTERED = DOMAIN + '_screen_wake_registered'


class ScreenWake:
    """An independent session pool. No agent data, display state or control API."""

    def __init__(self, auth, state):
        self.auth = auth
        self.state = state
        self.pending = {}
        self.sessions = AgentSessions(self._retire)

    def _retire(self, session):
        if event := self.pending.pop(session, None):
            event.set()

    def close(self):
        self.sessions.close()

    def _valid(self, binding):
        record = self.state['grants'].records.get(binding.device)
        return (record is not None and record is binding.approval
                and record.get('state') == 'approved'
                and record.get('user') == binding.user
                and record.get('endpoint') == binding.endpoint
                and binding.endpoint in self.state['endpoints'])

    def issue(self, proof, user_id, refresh_id):
        device = proof['deviceId']
        binding = DeviceBinding(device, user_id, proof['endpoint'],
                                self.state['grants'].records.get(device))
        if not refresh_id or not self._valid(binding):
            raise ValueError('Active screen binding required')
        return self.sessions.issue(binding, self._valid, refresh_token_id=refresh_id)

    async def authorize(self, session):
        user = await self.auth.async_get_user(session.binding.user)
        refresh = self.auth.async_get_refresh_token(session.refresh_token_id)
        if (not self.sessions.current(session) or not self._valid(session.binding)
                or not user or not user.is_active or not refresh or refresh.user.id != user.id):
            raise ValueError('Screen no longer authorized')
        return user

    def publish(self, data):
        # Only direct HA screen commands. Studio radar snapshots have separate
        # entity permissions and must never be treated as direct commands.
        if data.get('kind') != 'screen' or data.get('radar'):
            return
        for session, event in self.pending.items():
            if session.binding.endpoint == data.get('endpoint'):
                if data.get('action') == 'wake':
                    event.set()
                else:
                    event.clear()

    async def wait(self, token, seconds=25, allowed=lambda user: True):
        session = self.sessions.resolve(token)
        if not allowed(await self.authorize(session)) or session in self.pending:
            raise ValueError('Screen unavailable')
        event = self.pending[session] = asyncio.Event()
        try:
            try:
                async with asyncio.timeout(seconds):
                    await event.wait()
            except TimeoutError:
                return None
            user = await self.authorize(session)
            if not allowed(user):
                raise ValueError('Screen unavailable')
            return user if event.is_set() else None
        finally:
            self.pending.pop(session, None)


def setup(hass, state, grant, command, register_command):
    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView
    from homeassistant.components.http.auth_util import async_user_not_allowed_do_auth
    from homeassistant.core import callback

    @command('screen_session')
    @callback
    def screen_session(hass, connection, msg):
        try:
            proof, _ = grant(hass, connection)
            if not can_mint():
                raise ValueError('HTTPS or loopback required')
            wake = hass.data[DOMAIN]['screen_wake']
            lease = wake.issue(proof, connection.user.id, getattr(connection, 'refresh_token_id', None))
        except (ValueError, KeyError):
            connection.send_error(msg['id'], 'frame_denied', 'Screen session unavailable')
            return
        connection.send_result(msg['id'], lease)

    class WakeView(HomeAssistantView):
        url = ROUTE
        name = 'api:domosenso_frame:screen_wake'
        requires_auth = False
        cors_allowed = False

        async def post(self, request):
            wake = hass.data.get(DOMAIN, {}).get('screen_wake')
            tokens = request.headers.getall(HEADER, [])
            headers = {'Cache-Control': 'no-store'}
            if not wake or len(tokens) != 1 or not secure_channel(request) or request.can_read_body:
                return web.Response(status=401, headers=headers)
            try:
                result = await wake.wait(tokens[0], allowed=lambda user:
                    not async_user_not_allowed_do_auth(hass, user, request))
            except ValueError:
                return web.Response(status=401, headers=headers)
            return web.Response(status=200 if result else 204, headers=headers)

    if not hass.data.get(REGISTERED):
        hass.http.register_view(WakeView)
        hass.data[REGISTERED] = True
    register_command(hass, screen_session)
    wake = state['screen_wake'] = ScreenWake(hass.auth, state)

    @callback
    def publish(event):
        wake.publish(event.data)

    state['screen_wake_cancel'] = hass.bus.async_listen(DOMAIN + '_event', publish)
