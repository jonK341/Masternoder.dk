"""
Aggregator Dashboard Page Route
"""
from flask import Blueprint, Response, make_response, redirect, render_template, request
import os
import sys

aggregator_page_bp = Blueprint('aggregator_page', __name__)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@aggregator_page_bp.route('/aggregator', methods=['GET'])
@aggregator_page_bp.route('/aggregator/', methods=['GET'])
def aggregator_index():
    """Aggregator hub — prefer Ops merge; keep page for embed/full-page fallback."""
    embedded = str(request.args.get('embedded') or '').strip().lower() in ('1', 'true', 'yes')
    if not embedded and str(request.args.get('full') or '').strip().lower() not in ('1', 'true', 'yes'):
        return redirect('/ops#aggregator', code=302)

    candidates = [
        os.path.join(_REPO_ROOT, 'aggregator', 'index.html'),
        os.path.join(_REPO_ROOT, 'vidgenerator', 'aggregator', 'index.html'),
        '/var/www/html/aggregator/index.html',
        '/var/www/html/vidgenerator/aggregator/index.html',
        '/var/www/html/vidgenerator/vidgenerator/aggregator/index.html',
    ]
    index_file = next((p for p in candidates if os.path.exists(p)), None)

    try:
        if index_file:
            try:
                with open(index_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                response = Response(content, mimetype='text/html; charset=utf-8')
                response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
                response.headers['Pragma'] = 'no-cache'
                response.headers['Expires'] = '0'
                return response
            except Exception as read_error:
                print(f"[Aggregator Page] File read error: {read_error}", file=sys.stderr, flush=True)
                return Response(f'Error reading file: {str(read_error)}', status=500, mimetype='text/plain')
        
        # Try template rendering as fallback
        try:
            response = make_response(render_template('aggregator/index.html'))
            response.headers['Content-Type'] = 'text/html; charset=utf-8'
            response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'
            return response
        except Exception as template_error:
            print(f"[Aggregator Page] Template error: {template_error}", file=sys.stderr, flush=True)
        
        # Final fallback
        return Response('Aggregator page not found', status=404, mimetype='text/plain')
        
    except Exception as e:
        error_msg = f'Error loading aggregator page: {str(e)}'
        print(f"[Aggregator Page] {error_msg}", file=sys.stderr, flush=True)
        try:
            import traceback
            traceback.print_exc(file=sys.stderr)
        except:
            pass
        return Response(error_msg, status=500, mimetype='text/plain')

