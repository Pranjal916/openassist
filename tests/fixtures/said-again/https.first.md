# HTTPS Certificate Validation: Trust, Revocation, and Transparency

When you visit https://example.com, your browser performs a complex dance of cryptographic verification to ensure the server is who it claims to be. This walkthrough follows that process from the chain of trust to revocation checks and certificate transparency.

## The Chain of Trust

A server presents a leaf certificate, signed by an intermediate certificate authority, which is in turn signed by a root CA. Browsers and operating systems ship a root store: a curated list of root certificates they trust outright. Validation builds a path from the leaf up to one of those roots.

For each link in the chain the browser checks:

- **Signature**: the issuer's public key verifies the certificate's signature.
- **Validity period**: the current time falls between `notBefore` and `notAfter`.
- **Basic constraints**: only a CA certificate may sign other certificates, and `pathLenConstraint` limits depth.
- **Name matching**: the hostname matches a Subject Alternative Name entry on the leaf.

```
openssl s_client -connect example.com:443 -showcerts
```

## Revocation: CRLs and OCSP

A certificate can be revoked before it expires, for example after a key compromise. Certificate Revocation Lists are signed lists of revoked serial numbers that clients download. OCSP lets a client ask the CA's responder about one certificate in real time, which leaks browsing history to the CA and adds latency. OCSP stapling fixes both: the server fetches a signed, time-stamped OCSP response and staples it to the TLS handshake. Many browsers soft-fail when a responder is unreachable, which weakens revocation in practice.

## Certificate Transparency

Certificate Transparency (RFC 6962) requires CAs to publish every certificate they issue to public, append-only logs. The log returns a Signed Certificate Timestamp, which the server delivers in the certificate, a TLS extension or a stapled OCSP response. Chrome and Safari require SCTs from multiple independent logs, and domain owners monitor the logs to spot certificates issued for their names without permission.

## Putting It Together

A successful validation means the chain reaches a trusted root, every signature and date checks out, the name matches, the certificate is not revoked, and it carries valid SCTs. Any failure produces the familiar full-page warning.
