"""Install a pinned official Google release, checking its published SHA512."""
import hashlib, io, json, os, tarfile, urllib.request
from pathlib import Path
release = json.loads(Path('/tmp/antigravity-release.json').read_text())[os.environ['TARGETARCH']]
with urllib.request.urlopen(release['url'], timeout=120) as response:
    archive = response.read()
if hashlib.sha512(archive).hexdigest() != release['sha512']:
    raise RuntimeError('Antigravity checksum mismatch')
with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as tar:
    member = tar.getmember('antigravity')
    if not member.isfile():
        raise RuntimeError('Expected executable file')
    binary = Path('/usr/local/bin/agy')
    binary.write_bytes(tar.extractfile(member).read())
    binary.chmod(0o755)
print('Installed official Antigravity CLI', release['version'])
