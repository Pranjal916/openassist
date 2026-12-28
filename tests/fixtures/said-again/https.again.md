# HTTPS Certificate Validation: Trust, Transparency, and Revocation

Every time a browser connects to an HTTPS site, it must decide whether the certificate the server offers is genuine. That decision rests on three pillars: a chain of trust back to a root, checks that the certificate has not been revoked, and certificate transparency logs that make mis-issuance visible.

## Building the Chain of Trust

The server sends its leaf certificate together with one or more intermediate certificates. The browser links each certificate to the one that signed it until it reaches a root certificate that already sits in its root store, the list of authorities the browser or operating system trusts.

At each step it verifies:

- **Signature**: the issuer's public key validates the signature on the certificate.
- **Dates**: the current time lies between `notBefore` and `notAfter`.
- **Constraints**: the issuer is marked as a CA, and `pathLenConstraint` is respected.
- **Hostname**: the requested name appears in the leaf's Subject Alternative Name list.

## Checking for Revocation

Certificates are sometimes revoked early, for instance when a private key leaks. Certificate Revocation Lists publish revoked serial numbers in bulk. OCSP queries the CA's responder about a single certificate, at the cost of latency and privacy. With OCSP stapling, the server attaches a recent signed OCSP response to the TLS handshake itself, so the client does not have to ask. Because browsers often soft-fail when revocation data is missing, revocation is weaker than it looks.

## Certificate Transparency Logs

Under Certificate Transparency, CAs submit each certificate to public, append-only logs, which return a Signed Certificate Timestamp. Browsers such as Chrome and Safari expect SCTs from several independent logs, and site owners watch the logs for certificates they never requested.

## Summary

The certificate is accepted only when the chain reaches a trusted root, the signatures, dates and name all check out, revocation checks pass, and valid SCTs are present. Otherwise the browser shows a warning.
