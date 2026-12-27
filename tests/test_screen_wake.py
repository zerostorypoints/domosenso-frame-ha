"""Screen wake is granted to one device and only for a live sleep interval."""
import asyncio
import importlib
from types import SimpleNamespace
import pytest
from test_timer_api import api_rig

def rig():
    api_rig()
    module = importlib.import_module('timer_package.screen_wake')
    user = SimpleNamespace(id='user', is_active=True)
    async def get_user(uid):
        return user if uid == user.id else None
    auth = SimpleNamespace(async_get_user=get_user,
        async_get_refresh_token=lambda rid: SimpleNamespace(user=user) if rid=='valid' else None)
    proof = dict(deviceId='panel', endpoint='living')
    record = dict(user=user.id, endpoint='living', state='approved')
    state = dict(grants=SimpleNamespace(records={'panel': record}), endpoints={'living': {}})
    wake = module.ScreenWake(auth, state)
    def issue():
        return wake.issue(proof, user.id, 'valid')['token']
    return wake, issue, state, user

def test_fresh_events_only_and_no_cross_endpoint_delivery():
    async def exercise():
        wake, issue, _, _ = rig()
        token = issue()
        wake.publish(dict(kind='screen', endpoint='living', action='wake'))
        assert await wake.wait(token, 0.01) is None
        task = asyncio.create_task(wake.wait(token, 0.2))
        await asyncio.sleep(0)
        wake.publish(dict(kind='screen', endpoint='other', action='wake'))
        wake.publish(dict(kind='timers', endpoint='living', action='wake'))
        await asyncio.sleep(0)
        assert not task.done()
        wake.publish(dict(kind='screen', endpoint='living', action='wake'))
        assert (await task).id == 'user'
        assert await wake.wait(token, 0.01) is None
    asyncio.run(exercise())

def test_lease_denial_and_release_win_over_pending_wake():
    async def exercise():
        for change in ('revoke','replace','disable','rotate','close','release','logout','radar'):
            wake, issue, state, user = rig()
            token = issue()
            with pytest.raises(ValueError):
                await wake.wait('invalid', 0.01)
            task = asyncio.create_task(wake.wait(token, 0.08))
            await asyncio.sleep(0)
            event = dict(kind='screen', endpoint='living', action='wake')
            wake.publish(dict(event, radar=change=='radar'))
            records = state['grants'].records
            if change=='revoke':records['panel']['state']='revoked'
            if change=='replace':records['panel']=dict(records['panel'])
            if change=='disable':user.is_active=False
            if change=='rotate':issue()
            if change=='close':wake.close()
            if change=='logout':wake.auth.async_get_refresh_token=lambda rid:None
            if change=='release':wake.publish(dict(event,action='release'))
            if change in ('release','radar'):assert await task is None
            else:
                with pytest.raises(ValueError):await task
    asyncio.run(exercise())
