"""A bounded HTTP channel for one paired Frame’s Home Status agent."""

from asyncio import timeout
from dataclasses import dataclass, field
from hashlib import sha256
from ipaddress import ip_address
import json
import re
import secrets
from time import monotonic

import voluptuous as vol

from .co2_proposal import DOMAIN
from .co2_shadow import DECISIONS
from .home_status import REASONS
from .home_status_insights import WEATHER_REASONS
from .home_status_lighting import DECISIONS as LIGHTING_DECISIONS, REASONS as LIGHTING_REASONS

from .school_departures import CHOICES, TOOLS
from .school_commute import CLOTHES

AGENT_URL = '/api/domosenso_frame/home_status_agent'
TOKEN_HEADER = 'X-DomoSenso-Agent-Token'
TOKEN_TTL = 24 * 60 * 60
TOKEN_LIMIT = 64
MAX_BODY = 1024
TOKEN_FORMAT = re.compile(r'[a-zA-Z0-9_-]{43}')
JOB_ID = vol.Match(r'^[0-9a-f]{32}$')
VIEW_REGISTERED = DOMAIN + '_home_status_agent_http_registered'
AGENT_VERSIONS = (1, 2)


def arm(reasons):
    return vol.Any(None, vol.Schema({
        vol.Required('decision'): vol.In(DECISIONS),
        vol.Required('reasons'): vol.All([vol.In(reasons)], vol.Length(max=3)),
    }))


ARM = arm(REASONS)
ARM_V2 = arm(REASONS + WEATHER_REASONS)
JOB_SCHEMA = vol.Schema({vol.Required('version'): vol.In(AGENT_VERSIONS), vol.Required('action'): 'job'})
RESULT_SCHEMA = {
    version: vol.Schema({
        vol.Required('version'): version, vol.Required('action'): 'result',
        vol.Required('jobId'): JOB_ID, vol.Required('withProfile'): validator,
        vol.Required('withoutProfile'): validator, vol.Required('screenOn'): bool,
    }) for version, validator in ((1, ARM), (2, ARM_V2))
}

LIGHTING_RESULT_FIELDS = {'jobId': JOB_ID, 'decision': vol.In(LIGHTING_DECISIONS),
                          'reason': vol.Any(None, vol.In(LIGHTING_REASONS))}
LIGHTING_SCHEMA = {
    action: vol.Schema({
        vol.Required('version'): 1, vol.Required('action'): action,
        **{vol.Required(key): value for key, value in fields.items()},
    }) for action, fields in (('lighting_job', {}), ('lighting_result', LIGHTING_RESULT_FIELDS))
}


PLANT_PICK = vol.Match(r'^(?:soil|cold|draft|inspect|identify|unavailable|keep|(?:warm|light)_[12])$')
PLANT_RESULT_FIELDS = {'jobId': JOB_ID, 'pick': PLANT_PICK}
PLANT_SCHEMA = {
    action: vol.Schema({
        vol.Required('version'): vol.In((1, 2)), vol.Required('action'): action,
        **{vol.Required(key): value for key, value in fields.items()},
    }) for action, fields in (('plant_job', {}), ('plant_result', PLANT_RESULT_FIELDS))
}


SCHOOL_SCHEMA = {
    action: {version: vol.Schema({
        vol.Required('version'):version, vol.Required('action'):action,
        **{vol.Required(key):spec for key,spec in fields.items()},
        **({vol.Required('clothing'):vol.Any(None,vol.In(CLOTHES))}
           if version == 2 and action == 'school_result' else {}),
    }) for version in (1,2)} for action,fields in (
        ('school_job',{}),
        ('school_read',{'jobId':JOB_ID,'tool':vol.In(TOOLS)}),
        ('school_result',{'jobId':JOB_ID,'choice':vol.In(CHOICES + ('bus','walk_umbrella'))}),
    )
}


@dataclass(frozen=True, eq=False)
class DeviceBinding:
    device: str
    user: str
    endpoint: str
    approval: dict | None = field(default=None, repr=False)

    def __eq__(self, other):
        if not isinstance(other, DeviceBinding):
            return NotImplemented
        return ((self.device, self.user, self.endpoint) == (other.device, other.user, other.endpoint)
                and self.approval is other.approval)


@dataclass(eq=False)
class NativeSession:
    binding: DeviceBinding
    expires: float
    token_digest: bytes = field(repr=False)
    refresh_token_id: str | None = field(default=None, repr=False)
    provider: object = field(default=None, repr=False)
    user: object = field(default=None, repr=False)
    subscriptions: dict = field(default_factory=dict, repr=False)


class AgentSessions:
    def __init__(self, retired, *, clock=monotonic, limit=TOKEN_LIMIT):
        self.retired = retired
        self.clock = clock
        self.limit = limit
        self.tokens = {}
        self.devices = {}

    def retire(self, session):
        self.tokens.pop(session.token_digest, None)
        if self.devices.get(session.binding.device) is session:
            self.devices.pop(session.binding.device)
        self.retired(session)

    def issue(self, binding, binding_valid=lambda _: True, *, refresh_token_id=None, provider=None):
        now = self.clock()
        for session in tuple(self.devices.values()):
            if session.expires <= now or not binding_valid(session.binding):
                self.retire(session)
        if previous := self.devices.get(binding.device):
            self.retire(previous)
        if len(self.devices) >= self.limit:
            raise ValueError('Ventilation agent session capacity reached')
        token = secrets.token_urlsafe(32)
        digest = sha256(token.encode('ascii')).digest()
        session = NativeSession(binding, now + TOKEN_TTL, digest, refresh_token_id, provider)
        self.tokens[digest] = self.devices[binding.device] = session
        return {'token': token, 'expiresIn': TOKEN_TTL}

    def current(self, session):
        return self.tokens.get(session.token_digest) is session and self.clock() < session.expires

    def resolve(self, token):
        if not isinstance(token, str) or not TOKEN_FORMAT.fullmatch(token):
            raise ValueError('Ventilation agent token required')
        session = self.tokens.get(sha256(token.encode('ascii')).digest())
        if not session:
            raise ValueError('Ventilation agent token invalid')
        if not self.current(session):
            self.retire(session)
            raise ValueError('Ventilation agent token expired')
        return session

    def close(self):
        for session in tuple(self.devices.values()):
            self.retire(session)


def validate_payload(payload):
    if not isinstance(payload, dict) or type(payload.get('version')) is not int:
        raise ValueError('Invalid ventilation agent request')
    command = payload.get('action')
    if isinstance(command, str) and command in LIGHTING_SCHEMA:
        return LIGHTING_SCHEMA[command](payload)
    if isinstance(command, str) and command in PLANT_SCHEMA:
        return PLANT_SCHEMA[command](payload)
    if isinstance(command, str) and command in SCHOOL_SCHEMA:
        validator = SCHOOL_SCHEMA[command].get(payload['version'])
        if not validator:
            raise ValueError('Unsupported school protocol')
        return validator(payload)
    if command == 'job':
        return JOB_SCHEMA(payload)
    if command == 'result' and payload['version'] in RESULT_SCHEMA:
        return RESULT_SCHEMA[payload['version']](payload)
    raise ValueError('Unknown ventilation agent action')


def _unique_json(fields):
    result = {}
    for key, value in fields:
        if key in result:
            raise ValueError('Duplicate request field')
        result[key] = value
    return result


def secure_channel(request):
    if request is None:
        return False
    if request.secure:
        return True
    try:
        return ip_address(request.remote).is_loopback
    except ValueError:
        return False


def can_mint():
    from homeassistant.helpers.http import current_request

    return secure_channel(current_request.get())


def register_view(hass):
    """The registered route follows the current integration across entry reloads."""
    if hass.data.get(VIEW_REGISTERED):
        return
    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView
    from homeassistant.components.http.auth_util import async_user_not_allowed_do_auth

    class AgentView(HomeAssistantView):
        url = AGENT_URL
        name = 'api:domosenso_frame:home_status_agent'
        requires_auth = False
        cors_allowed = False

        async def post(self, request):
            state = hass.data.get(DOMAIN, {})
            shadow = state.get('co2_shadow')
            agent = shadow.home_status.agent if shadow and shadow.home_status else None
            tokens = request.headers.getall(TOKEN_HEADER, [])
            try:
                if not agent or len(tokens) != 1 or not secure_channel(request):
                    raise ValueError('Ventilation agent session required')
                native = await agent.authenticate_native(tokens[0])
                if async_user_not_allowed_do_auth(hass, native.user, request):
                    raise ValueError('Ventilation agent user cannot authenticate here')
            except ValueError:
                # Rotation and expiry are normal for this opaque capability.
                # Keep those failures separate from HA account login/IP bans.
                return self.json({'error': 'agent_session_denied'}, 401, headers={'Cache-Control': 'no-store'})

            if request.content_type != 'application/json' or request.headers.get('Content-Encoding'):
                raise web.HTTPUnsupportedMediaType
            if request.content_length is not None and request.content_length > MAX_BODY:
                raise web.HTTPRequestEntityTooLarge(max_size=MAX_BODY, actual_size=request.content_length)
            body = bytearray()
            try:
                async with timeout(5):
                    async for chunk in request.content.iter_chunked(MAX_BODY + 1):
                        if len(body) + len(chunk) > MAX_BODY:
                            raise web.HTTPRequestEntityTooLarge(max_size=MAX_BODY, actual_size=len(body) + len(chunk))
                        body.extend(chunk)
                payload = validate_payload(json.loads(body.decode('utf-8'), object_pairs_hook=_unique_json))
            except TimeoutError:
                raise web.HTTPRequestTimeout from None
            except (ValueError, UnicodeError, vol.Invalid, RecursionError):
                raise web.HTTPBadRequest from None

            try:
                await agent.authorize_native(native)
            except ValueError:
                # Rotation and expiry are normal for this opaque capability.
                # Keep those failures separate from HA account login/IP bans.
                return self.json({'error': 'agent_session_denied'}, 401, headers={'Cache-Control': 'no-store'})
            try:
                result = await agent.native_dispatch(native, payload)
            except ValueError:
                raise web.HTTPConflict from None
            return self.json(result, headers={'Cache-Control': 'no-store'})

    hass.http.register_view(AgentView)
    hass.data[VIEW_REGISTERED] = True
