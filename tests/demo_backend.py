"""Small backend with bugs planted on purpose, for testing the audit tools. Never deploy it."""
import json,socketserver,sys,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
U={"a":dict(id="a",email="anna@example.com",role="user",premium=False,password_hash="$2b$12$abcdefghijklmnopqrstuv"),"b":dict(id="b",email="ben@example.com",role="user",premium=False,password_hash="$2b$12$zzzz")}
TOK={"tok-aaaa-1111-2222":"a","tok-bbbb-1111-2222":"b"};BOOK=[]
class H(BaseHTTPRequestHandler):
    def log_message(s,*a):pass
    def out(s,c,o):
        b=json.dumps(o).encode();s.send_response(c);s.send_header("content-type","application/json");s.send_header("content-length",str(len(b)));s.send_header("set-cookie","sid=verysecretcookievalue; Path=/");s.end_headers();s.wfile.write(b)
    def me(s):return TOK.get((s.headers.get("authorization")or"").replace("Bearer ",""))
    def body(s):
        try:return json.loads(s.rfile.read(int(s.headers.get("content-length",0)))or b"{}")
        except ValueError:return None
    def do_GET(s):
        m=s.me()
        if s.path=="/api/health":return s.out(200,{"ok":True})
        if not m:return s.out(401,{"error":"unauthorized"})
        if s.path=="/api/me":return s.out(200,U[m])
        if s.path.startswith("/api/users/"):return s.out(200,U.get(s.path.split("/")[-1],{}))   # planted IDOR
        if s.path=="/api/redir":s.send_response(302);s.send_header("location","https://evil.example/");s.send_header("content-length","0");return s.end_headers()
        if s.path.startswith("/api/items"):return s.out(200,[{"id":i,"title":f"Item {i}"} for i in range(500)])
        s.out(404,{"error":"not found"})
    def do_PATCH(s):
        b=s.body();m=s.me();U[m].update(b);s.out(200,U[m])                                        # planted mass assignment
    def do_POST(s):
        b=s.body()
        if s.path=="/api/auth/login":return s.out(401,{"error":"bad credentials","token":"tok-xyz-should-hide"}) # planted: no rate limit
        if s.path=="/api/auth/login2":return s.out(200,{"data":{"accessToken":"tok-aaaa-1111-2222"}})
        if b is None:return s.out(400,{"error":"malformed JSON"})
        taken=any(x["slot"]==b["slot"] for x in BOOK);time.sleep(.05)                             # planted race
        if taken:return s.out(409,{"error":"taken"})
        BOOK.append(dict(slot=b["slot"],user=s.me()));s.out(201,{"id":len(BOOK),"slot":b["slot"]})
class Server(ThreadingHTTPServer):
    def server_bind(s):
        socketserver.TCPServer.server_bind(s);s.server_name,s.server_port="127.0.0.1",s.server_address[1]  # no slow name lookup on macOS
Server(("127.0.0.1",int(sys.argv[1]) if len(sys.argv)>1 else 8099),H).serve_forever()
