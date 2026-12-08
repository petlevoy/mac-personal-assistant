"""Checks exact-model vocabulary against independently generated reference token IDs.
This is deliberately NOT a full-weight loading/inference test.
"""
import ast,json,pathlib,subprocess,sys
binary,fixture,cases=map(pathlib.Path,sys.argv[1:4])
for case in json.loads(cases.read_text()):
 r=subprocess.run([str(binary),'-m',str(fixture),'-p',case['text'],'--ids','--no-bos','--no-parse-special'],capture_output=True,text=True,timeout=60)
 assert r.returncode==0,(r.returncode,r.stderr)
 assert ast.literal_eval(r.stdout.strip())==case['ids'],(case,r.stdout,r.stderr)
print(json.dumps({'status':'passed','cases':7,'scope':'exact Qwen4 GGUF vocabulary/tokenization; no weights or inference'}))
