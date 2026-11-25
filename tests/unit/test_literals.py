import pytest
from onemanband.literals import contains, extract

CASES = [
    ("Use `pnpm install`.", {"pnpm install"}),
    ("Run `npm test` and `npm run lint`", {"npm test", "npm run lint"}),
    ("See https://example.com/docs.", {"https://example.com/docs"}),
    ("(https://a.io/x?y=1)", {"https://a.io/x?y=1"}),
    ("Edit ./src/main.py", {"./src/main.py"}),
    ("Go to ../config/app.yml now", {"../config/app.yml"}),
    ("Open ~/notes/todo.txt", {"~/notes/todo.txt"}),
    (r"Path C:\Users\me\file.txt", {r"C:\Users\me\file.txt"}),
    ("Use src/utils/helpers.ts", {"src/utils/helpers.ts"}),
    ("Set .nvmrc to 20", {".nvmrc"}),
    ("Copy .env.local first", {".env.local"}),
    ("Pass --verbose", {"--verbose"}),
    ("Use -v or --dry-run", {"-v", "--dry-run"}),
    ("Export API_KEY", {"API_KEY"}),
    ("Set NODE_ENV and PORT", {"NODE_ENV", "PORT"}),
    ("Requires Node v18.2.0", {"v18.2.0"}),
    ("Target 3.11 or newer", {"3.11"}),
    ("install pkg@1.4.2", {"@1.4.2", "1.4.2"}),
    ("use react@18", {"@18"}),
    ("two-space indent", {"2 space"}),
    ("Use 2-space indent", {"2 space"}),
    ("Keep lines under 88 characters", {"88 char"}),
    ("Timeout is 30 seconds", {"30 s"}),
    ("Wait 30s", {"30 s"}),
    ("dos tabs per level", {"2 tab"}),
    ("@import ./shared/rules.md", {"./shared/rules.md"}),
    ("@import 'base.css';", {"base.css"}),
    ("```bash\nnpm ci\nnpm test\n```", {"npm ci", "npm test"}),
    ("Run:\n```\nmake build\n```\nthen `make test`", {"make build", "make test"}),
    ("Just plain prose with nothing special", set()),
    ("Use `--flag` here", {"--flag"}),
    ("Max 5 MB uploads", {"5 mb"}),
    ("Retry after 10 minutes", {"10 min"}),
    ("Use fifteen words", {"15 word"}),
    ("Set TIMEOUT=30s", {"TIMEOUT", "30 s"}),
    ("Docs at https://x.dev/v2.1/guide, see below", {"https://x.dev/v2.1/guide", "v2.1"}),
    ("Run `./scripts/build.sh --fast`", {"./scripts/build.sh --fast", "./scripts/build.sh", "--fast"}),
    ("version 1.2.3.", {"1.2.3"}),
    ("Never commit `.env`; see docs/setup.md.", {".env", "docs/setup.md"}),
    ("Set `NODE_ENV=production` before build", {"NODE_ENV=production", "NODE_ENV"}),
]


CASES += [
    ("Wait 2.5 seconds", {"2.5", "2.5 s"}),
    ("Allow 0.5 MB and 1.5-hour runs", {"0.5", "1.5", "0.5 mb", "1.5 h"}),
]


def test_cases_count():
    assert len(CASES) == 42


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_extract_literals_table(text, expected):
    assert extract(text) == expected


def test_contains():
    assert contains("Use two-space indent", "2 space")
    assert contains("run `pnpm   install` now", "pnpm install")
    assert contains("Keep it to 88 chars", "88 char")
    assert not contains("use npm", "pnpm")
