package pawabase_gateway

import (
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"time"
)

type tokenHeader struct {
	Alg string `json:"alg"`
	Kid string `json:"kid"`
}

type claims struct {
	Iss    string   `json:"iss"`
	Sub    string   `json:"sub"`
	Jti    string   `json:"jti"`
	Role   string   `json:"role"`
	Scopes []string `json:"scopes"`
	Exp    int64    `json:"exp"`
	Nbf    int64    `json:"nbf"`
	RL     int      `json:"rl"`
}

var (
	errInvalid = errors.New("invalid_key")
	errExpired = errors.New("expired_key")
)

// decodeB64 reads base64 in either alphabet, with or without padding.
func decodeB64(s string) ([]byte, error) {
	s = strings.TrimRight(s, "=")
	s = strings.NewReplacer("+", "-", "/", "_").Replace(s)
	return base64.RawURLEncoding.DecodeString(s)
}

// parseKeys reads entries of the form "kid:publickey" (or just "publickey").
func parseKeys(entries []string) (map[string]ed25519.PublicKey, error) {
	keys := map[string]ed25519.PublicKey{}
	for _, entry := range entries {
		kid, raw := "", entry
		if i := strings.Index(entry, ":"); i >= 0 {
			kid, raw = entry[:i], entry[i+1:]
		}
		b, err := decodeB64(strings.TrimSpace(raw))
		if err != nil || len(b) != ed25519.PublicKeySize {
			return nil, errors.New("pawabase_gateway: public key " + kid + " is not a 32-byte ed25519 key")
		}
		keys[kid] = ed25519.PublicKey(b)
	}
	return keys, nil
}

// verify checks the signature, the algorithm, the dates and the issuer of a key. It never touches the network.
func verify(token string, keys map[string]ed25519.PublicKey, issuer string, now time.Time) (*claims, string, error) {
	parts := strings.Split(token, ".")
	if len(parts) != 3 {
		return nil, "", errInvalid
	}
	rawHeader, err := decodeB64(parts[0])
	if err != nil {
		return nil, "", errInvalid
	}
	var head tokenHeader
	if json.Unmarshal(rawHeader, &head) != nil || head.Alg != "EdDSA" {
		return nil, "", errInvalid
	}
	sig, err := decodeB64(parts[2])
	if err != nil || len(sig) != ed25519.SignatureSize {
		return nil, "", errInvalid
	}
	signed := []byte(parts[0] + "." + parts[1])
	verified := false
	if key, ok := keys[head.Kid]; ok {
		verified = ed25519.Verify(key, signed, sig)
	} else if head.Kid == "" {
		for _, key := range keys {
			if ed25519.Verify(key, signed, sig) {
				verified = true
				break
			}
		}
	}
	if !verified {
		return nil, "", errInvalid
	}
	rawClaims, err := decodeB64(parts[1])
	if err != nil {
		return nil, "", errInvalid
	}
	var c claims
	if json.Unmarshal(rawClaims, &c) != nil || c.Role == "" || c.Exp == 0 {
		return nil, "", errInvalid
	}
	if issuer != "" && c.Iss != issuer {
		return nil, "", errInvalid
	}
	unix := now.Unix()
	if unix >= c.Exp {
		return nil, "", errExpired
	}
	if c.Nbf != 0 && unix < c.Nbf {
		return nil, "", errInvalid
	}
	return &c, head.Kid, nil
}
