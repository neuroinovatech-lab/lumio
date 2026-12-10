import os, sys
os.environ['PYTHONIOENCODING'] = 'utf-8'
sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')
exec(open('server.py', encoding='utf-8').read(), {'__name__': '__main__', '__file__': 'server.py'})
