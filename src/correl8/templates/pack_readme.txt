{% autoescape false %}
EVIDENCE PACK, {{ labels.tlp[c.classification] }}

Profile:  {{ p.display_name }}
Version:  {{ v.number }}, frozen {{ v.created_at | time }}
Policy:   {{ v.policy_version }}
Made:     {{ now | time }}, by Correl8

What is here
  exhibits/      the files the version cites, byte for byte as they arrived
  register.csv   what each exhibit is
  custody.csv    what was done with each exhibit, from the ledger
  manifest.json  the same facts for a program to read, with every hash
  SHA256SUMS     the hash of every file in the pack
  verify.py      checks the pack against SHA256SUMS

To check the pack, unpack it and run:  python3 verify.py

The exhibits came from criminals or from people who deal with them. Do not open them on a computer that matters.
Links and domains in the tables are written so that they do not open. The originals inside exhibits/ are untouched.
{% for e in c.exhibits if e.held_back %}{% if loop.first %}

Held back
{% endif %}
  {{ e.number }}  {{ e.held_back }} SHA-256 {{ e.sha256 }}
{% endfor %}
{% endautoescape %}
