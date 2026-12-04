from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.exceptions import SuspiciousFileOperation
from django.http import HttpResponseNotFound
 
 
class SafeStaticFilesHandler(StaticFilesHandler):
    """Map a static-file path traversal to 404 instead of letting it 500.
 
    ``runserver --insecure`` serves static files through ``StaticFilesHandler``
    (Dockerfile CMD). That handler runs before Django's middleware and exception
    handling and only converts ``Http404`` into a response. A ``/static/`` path that
    decodes to a ``..`` segment (e.g. ``/static/%2e%2e``) makes the staticfiles finder
    raise ``SuspiciousFileOperation`` -- the path check works and nothing outside the
    static root is served, but the exception is not converted, so it reaches the WSGI
    server as an unauthenticated HTTP 500 (issue #83).
 
    Such a path names no file the app serves, so SPEC.md section 3 ("missing object the
    caller would otherwise be allowed to see -> 404") makes 404 the right answer -- the
    same as any other ``/static/`` path that resolves to nothing. This subclass catches
    ``SuspiciousFileOperation`` and returns 404; genuine 404s and real files are
    unaffected.
    """
 
    def get_response(self, request):
        try:
            return super().get_response(request)
        except SuspiciousFileOperation:
            return HttpResponseNotFound()