"""Observe errors while distinguishing explicit viewport teardown."""
def capture_browser_errors(page):
    errors=[];pending_assets=set();revoked_assets=set()
    def failed(request):
        if not (request in revoked_assets and request.failure=='net::ERR_ABORTED'):
            errors.append(request.url+': '+str(request.failure))
        pending_assets.discard(request)
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('console',lambda message:errors.append(message.text) if message.type=='error' else None)
    page.on('request',lambda request:pending_assets.add(request) if '/assets/' in request.url else None)
    page.on('requestfinished',lambda request:pending_assets.discard(request))
    page.on('requestfailed',failed)
    # Only a request already in flight at an intentional hide/revoke may
    # cancel. Missing/truncated assets and all JS/console errors still fail.
    return errors,lambda:revoked_assets.update(pending_assets)
