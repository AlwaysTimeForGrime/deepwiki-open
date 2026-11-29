from pathlib import Path
import json, os, subprocess, sys
out=Path(__file__).resolve().parent
repo=Path('C:/Projects/deepwiki-open/.worktrees/test-target-review')
guard=repo/'experiments/required-test-target/guard.py'
expected=json.loads((out/'expected.json').read_text(encoding='utf-8'))
env=os.environ.copy()
env.update(PYTHONDONTWRITEBYTECODE='1', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTEST_ADDOPTS='-p no:cacheprovider')
results=[]
for entry in expected:
 name=entry['case']; cmd=[sys.executable,str(guard),str(out/'fixtures'/name)]
 for target in entry['targets']: cmd.extend(['--required',target])
 try:
  p=subprocess.run(cmd, cwd=str(out), env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
  code=p.returncode; stdout=p.stdout; stderr=p.stderr; failure=None
 except Exception as exc:
  code=None; stdout=''; stderr=''; failure=repr(exc)
 (out/'results'/name).mkdir(parents=True,exist_ok=True)
 (out/'results'/name/'stdout.txt').write_text(stdout,encoding='utf-8')
 (out/'results'/name/'stderr.txt').write_text(stderr,encoding='utf-8')
 item={**entry,'exit_code':code,'evaluator_failure':failure}
 results.append(item)
 (out/'results'/name/'result.json').write_text(json.dumps(item,indent=2)+'\n',encoding='utf-8')
(out/'results'/'summary.json').write_text(json.dumps(results,indent=2)+'\n',encoding='utf-8')
