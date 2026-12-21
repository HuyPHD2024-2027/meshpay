import json, hashlib, subprocess, re, unicodedata
from pathlib import Path
from urllib.request import urlopen
from concurrent.futures import ThreadPoolExecutor

papers = [["Byzantine Reliable Broadcast on Partially Connected Networks Under Message Adversaries","10.1109/2575-8411.2026.00058",[]],["Partition Detection in Byzantine Networks","10.1109/ICDCS60910.2024.00022",["https://arxiv.org/pdf/2408.14814"]],["RBFT: Redundant Byzantine Fault Tolerance","10.1109/ICDCS.2013.53",["https://www.iijlab.net/en/members/pierrelouis/5000a297.pdf"]],["Practical Byzantine Reliable Broadcast on Partially Connected Networks","10.1109/ICDCS51616.2021.00055",["https://arxiv.org/pdf/2104.03673","https://research.tudelft.nl/files/96336453/2104.03673.pdf"]],["Quorum Selection for Byzantine Fault Tolerance","10.1109/ICDCS.2019.00213",["https://conferences.computer.org/icdcs/2019/pdfs/ICDCS2019-49XpIlu3rRtYi2T0qVYnNX/7rH2hXOH1RkmmqRLWkbBRr/6ROVWhdvws3qigH5fUMxtk.pdf"]],["Efficient Data Forwarding in Mobile Social Networks with Diverse Connectivity Characteristics","10.1109/ICDCS.2014.12",["https://mcn.cse.psu.edu/paper/xiaomei-zhang/zhang-icdcs14.pdf"]],["Give2Get: Forwarding in Social Mobile Wireless Networks of Selfish Individuals","10.1109/ICDCS.2010.36",[]],["FastPay","",["https://arxiv.org/pdf/2003.11506"]],["DTN Routing as a Resource Allocation Problem","",["https://web.cs.ucla.edu/classes/cs217/2007SIGCOMM_DTNRouting.pdf","https://www3.cs.stonybrook.edu/~arunab/papers/sigcomm.pdf"]],["Blockchain Communication Vulnerabilities","",["https://arxiv.org/pdf/2603.02661"]]]
out = Path("reading")
out.mkdir(exist_ok=True)

def norm(s):
    return re.sub('[^a-z0-9]', '', unicodedata.normalize("NFKD", s.lower()))

def fetch(item):
    i, (title, doi, urls) = item
    link = 'https://doi.org/'+doi if doi else urls[0]
    entry = f'{i}. [{title}]({link})'
    def candidates():
        yield from urls
        if doi:
            for endpoint in ['https://api.openalex.org/works/'+link, 'https://api.semanticscholar.org/graph/v1/paper/DOI:'+doi+'?fields=openAccessPdf']:
                try:
                    data = json.load(urlopen(endpoint, timeout=12))
                    for loc in data.get('locations', []):
                        if loc.get('is_oa'):
                            yield loc.get('pdf_url')
                    yield (data.get('openAccessPdf') or {}).get('url')
                except Exception:
                    continue
    for url in candidates():
        if not url or not url.startswith('https://'):
            continue
        try:
            raw = urlopen(url, timeout=24).read(32000000)
            if not raw.startswith(b'%PDF'):
                continue
            subprocess.run(['pdfinfo','-'], input=raw, check=True, stdout=subprocess.PIPE)
            page = subprocess.check_output(['pdftotext','-f','1','-l','2','-','-'], input=raw).decode()
            if norm(title) not in norm(page):
                print(i,'title mismatch',page[:110])
                continue
            name = f'{i:02}-'+re.sub('[^A-Za-z0-9]+','-',title)[:65]+'.pdf'
            (out/name).write_bytes(raw)
            return entry+f' • [{name}]({url}) • SHA256 '+hashlib.sha256(raw).hexdigest()
        except Exception as e:
            print(i, str(e)[:80])
    return entry+' • link only'

with ThreadPoolExecutor(4) as pool:
    report = '\n\n'.join(pool.map(fetch, enumerate(papers,1)))
print(report)
(out/'READING.md').write_text('# ICDCS 2027 reading list\n\n'+report+'\n')
