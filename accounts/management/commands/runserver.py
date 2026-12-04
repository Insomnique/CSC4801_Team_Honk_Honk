from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.contrib.staticfiles.management.commands.runserver import (
    Command as StaticfilesRunserverCommand,
)
 
from accounts.staticfiles_handler import SafeStaticFilesHandler
 
 
class Command(StaticfilesRunserverCommand):
    """Use SafeStaticFilesHandler when runserver serves static files.
 
    ``accounts`` is listed after ``django.contrib.staticfiles`` in INSTALLED_APPS, so
    this command overrides the staticfiles ``runserver``. When the base command decides
    to serve static files (``--insecure`` or DEBUG), it wraps the WSGI handler in
    ``StaticFilesHandler``; we re-wrap it in ``SafeStaticFilesHandler`` so a ``/static/``
    path traversal returns 404 rather than an unhandled 500 (issue #83). Every other
    runserver behaviour is inherited unchanged.
    """
 
    def get_handler(self, *args, **options):
        handler = super().get_handler(*args, **options)
        if isinstance(handler, StaticFilesHandler):
            return SafeStaticFilesHandler(handler.application)
        return handler