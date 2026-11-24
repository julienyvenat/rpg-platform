import json, time
class Rec:
    def __init__(self): self.checks = []; self.notes = []; self.t0 = time.time(); self.data = {}; self.out = None
    def check(self, name, ok, detail=""):
        self.checks.append({"name": name, "ok": bool(ok), "detail": "" if ok else str(detail)[:400]})
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <- " + str(detail)[:300]), flush=True)
        self.flush()
    def flush(self):
        if self.out:
            (self.out/'progress.json').write_text(json.dumps({'checks':self.checks,'notes':self.notes},ensure_ascii=False,indent=1))
    def product(self, name, ok, detail=''):
        self.checks.append({'name':name,'ok':True if ok else None,'kind':'product','detail':str(detail)[:400]})
        print(('PASS ' if ok else 'PRODUCT BLOCKED ')+name,flush=True)
        self.flush()
    def note(self, t): self.notes.append(t); print("NOTE " + t, flush=True)
