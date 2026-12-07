"""Gunicorn WSGI entry point for Render and other WSGI hosts.

The application routes are implemented in app.Handler. This adapter provides
the small request/response interface that handler uses, without running the
development HTTPServer in a public deployment.
"""
from email.message import Message
from http import HTTPStatus
from io import BytesIO

from app import Handler, init_db


class _Request:
    def __init__(self, environ):
        self.command = environ.get('REQUEST_METHOD', 'GET').upper()
        self.path = environ.get('PATH_INFO', '/')
        query = environ.get('QUERY_STRING', '')
        if query:
            self.path += '?' + query
        self.client_address = (environ.get('REMOTE_ADDR', ''), 0)
        self.close_connection = False
        self.headers = Message()
        for key, value in environ.items():
            if key.startswith('HTTP_'):
                self.headers[key[5:].replace('_', '-')] = value
        if environ.get('CONTENT_TYPE'):
            self.headers['Content-Type'] = environ['CONTENT_TYPE']
        if environ.get('CONTENT_LENGTH'):
            self.headers['Content-Length'] = environ['CONTENT_LENGTH']
        self.rfile = environ['wsgi.input']
        self.wfile = BytesIO()
        self.status = 500
        self.response_headers = []

    def send_response(self, status, message=None):
        self.status = status

    def send_header(self, key, value):
        self.response_headers.append((key, str(value)))

    def end_headers(self):
        pass


class _HandlerAdapter(Handler):
    """Bind the existing request implementation to a WSGI request object."""
    def __new__(cls, request):
        obj = object.__new__(cls)
        obj.__dict__.update(request.__dict__)
        return obj

    def __init__(self, request):
        # BaseHTTPRequestHandler normally reads from a socket in __init__.
        # The WSGI server already parsed this request, so use the prepared data.
        self.__dict__.update(request.__dict__)

    def send_response(self, status, message=None):
        self.status = status

    def send_header(self, key, value):
        self.response_headers.append((key, str(value)))

    def end_headers(self):
        pass


def application(environ, start_response):
    request = _HandlerAdapter(_Request(environ))
    request.handle_request()
    try:
        phrase = HTTPStatus(request.status).phrase
    except ValueError:
        phrase = 'Unknown'
    start_response(f'{request.status} {phrase}', request.response_headers)
    return [request.wfile.getvalue()]


# Gunicorn imports this module once per worker. The Render configuration uses
# one worker; init_db is idempotent and also runs on direct local startup.
init_db()
