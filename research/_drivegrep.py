import subprocess, json, base64, time, urllib.request, urllib.parse, sys
def b64url(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
key = json.loads(subprocess.check_output(["gcloud","secrets","versions","access","latest","--secret=darpa-google-ads-key","--project=darpa-pipeline"], text=True))
client_email=key["client_email"]; pk=key["private_key"]; open("/tmp/_sa.pem","w").write(pk)
now=int(time.time())
h=b64url(json.dumps({"alg":"RS256","typ":"JWT"}).encode())
c=b64url(json.dumps({"iss":client_email,"sub":"redacted@example.com","scope":"https://www.googleapis.com/auth/drive.readonly","aud":"https://oauth2.googleapis.com/token","iat":now,"exp":now+3600}).encode())
inp=f"{h}.{c}".encode(); sig=b64url(subprocess.check_output(["openssl","dgst","-sha256","-sign","/tmp/_sa.pem"],input=inp))
jwt=f"{h}.{c}.{sig}"
body=urllib.parse.urlencode({"grant_type":"urn:ietf:params:oauth:grant-type:jwt-bearer","assertion":jwt}).encode()
tok=json.loads(urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token",data=body,method="POST")).read())["access_token"]
def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization":f"Bearer {tok}"})).read()
action = sys.argv[1]
if action == "list":
    fid = sys.argv[2]
    u="https://www.googleapis.com/drive/v3/files?"+urllib.parse.urlencode({"q":f"\"{fid}\" in parents","corpora":"allDrives","supportsAllDrives":"true","includeItemsFromAllDrives":"true","pageSize":"100","fields":"files(name,mimeType,id)"})
    for f in json.loads(get(u)).get("files",[]): print(f["mimeType"].split(".")[-1],"|",f["name"],"|",f["id"])
elif action == "doc":
    fid = sys.argv[2]
    u=f"https://www.googleapis.com/drive/v3/files/{fid}/export?mimeType=text/plain"
    print(get(u).decode("utf-8","replace")[:4000])
