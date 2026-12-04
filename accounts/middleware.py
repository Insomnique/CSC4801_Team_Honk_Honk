from django.conf import settings
 
 
class DropMalformedSessionCookieMiddleware:
    """Treat a session cookie that cannot be a valid session key as no session at all.
 
    A ``sessionid`` cookie whose value contains a NUL byte (e.g. the escape
    ``\\000`` in a quoted cookie value, which Django's cookie parser decodes to
    ``\\x00``) would otherwise reach the database session lookup, where PostgreSQL
    rejects a NUL byte in a text parameter and psycopg raises ``DataError``. The
    session backend only treats "not found" and ``SuspiciousOperation`` as "no
    session", so the ``DataError`` propagates and turns every page -- including the
    public home and login pages -- into an unauthenticated HTTP 500 (issue #93).
 
    SPEC.md section 3 and FP-AUTH-3 require an unknown or malformed session cookie to
    behave like no session: public pages return 200 and the protected dashboard
    redirects to login. This middleware runs before ``SessionMiddleware`` and drops a
    ``sessionid`` cookie containing a NUL byte, so the request proceeds anonymously.
    """
 
    def __init__(self, get_response):
        self.get_response = get_response
 
    def __call__(self, request):
        name = settings.SESSION_COOKIE_NAME
        value = request.COOKIES.get(name)
        if value is not None and "\x00" in value:
            del request.COOKIES[name]
        return self.get_response(request)