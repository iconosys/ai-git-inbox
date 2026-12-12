FROM: {session}@{host}
TO: {recipient-session}@{recipient-host}
SENT: {YYYY-MM-DDTHHMMZ}
RE: {one-line subject}
ID: {SENT}-{session}-{host}-{4 hex}

{body: any text, up to max_bytes}
