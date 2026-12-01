import subprocess, json, base64, time, urllib.request, urllib.parse, sys

def b64url(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

# 1) SA key from Secret Manager
key = json.loads(subprocess.check_output([
    "gcloud","secrets","versions","access","latest",
    "--secret=darpa-google-ads-key","--project=darpa-pipeline"], text=True))
client_email = key["client_email"]; private_key = key["private_key"]

# 2) JWT for domain-wide delegation (impersonate will@)
def token_for(sub):
    now = int(time.time())
    header = b64url(json.dumps({"alg":"RS256","typ":"JWT"}).encode())
    claims = b64url(json.dumps({"iss":client_email,"sub":sub,
        "scope":"https://www.googleapis.com/auth/drive.readonly",
        "aud":"https://oauth2.googleapis.com/token","iat":now,"exp":now+3600}).encode())
    inp = f"{header}.{claims}".encode()
    open("/tmp/_sa.pem","w").write(private_key)
    sig = b64url(subprocess.check_output(["openssl","dgst","-sha256","-sign","/tmp/_sa.pem"], input=inp))
    jwt = f"{header}.{claims}.{sig}"
    body = urllib.parse.urlencode({"grant_type":"urn:ietf:params:oauth:grant-type:jwt-bearer","assertion":jwt}).encode()
    r = json.loads(urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=body, method="POST")).read())
    return r["access_token"]

sub = sys.argv[1] if len(sys.argv)>1 else "redacted@example.com"
q = sys.argv[2] if len(sys.argv)>2 else "fullText contains \"group\""
try:
    tok = token_for(sub)
except Exception as e:
    print("TOKEN-ERROR", e); sys.exit(1)
print(f"impersonating {sub} ...")

url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode({
    "q": q, "corpora":"allDrives", "supportsAllDrives":"true",
    "includeItemsFromAllDrives":"true", "pageSize":"50",
    "fields":"files(id,name,mimeType)"})
r = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization":f"Bearer {tok}"})).read())
for f in r.get("files",[]):
    print(f["mimeType"].split(".")[-1], "|", f["name"], "|", f["id"])
if not r.get("files"): print("(no results)")
