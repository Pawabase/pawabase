// Package keys makes and signs Pawabase API keys. The private key never leaves whoever issues keys; the edge and the
// services only hold the public half.
package keys

import (
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
)

// Claims is the body of a key.
type Claims struct {
	Iss    string   `json:"iss,omitempty"`
	Sub    string   `json:"sub,omitempty"`
	Jti    string   `json:"jti,omitempty"`
	Role   string   `json:"role"`
	Scopes []string `json:"scopes,omitempty"`
	Exp    int64    `json:"exp"`
	Nbf    int64    `json:"nbf,omitempty"`
	RL     int      `json:"rl,omitempty"`
}

var enc = base64.RawURLEncoding

// Generate makes a key pair.
func Generate() (ed25519.PublicKey, ed25519.PrivateKey, error) {
	return ed25519.GenerateKey(rand.Reader)
}

// EncodePublic is the form the edge's publicKeys setting takes.
func EncodePublic(pub ed25519.PublicKey) string { return enc.EncodeToString(pub) }

// EncodePrivate stores the 32-byte seed.
func EncodePrivate(priv ed25519.PrivateKey) string { return enc.EncodeToString(priv.Seed()) }

// DecodePrivate reads a seed written by EncodePrivate.
func DecodePrivate(s string) (ed25519.PrivateKey, error) {
	seed, err := enc.DecodeString(strings.TrimSpace(s))
	if err != nil || len(seed) != ed25519.SeedSize {
		return nil, errors.New("keys: not an ed25519 seed")
	}
	return ed25519.NewKeyFromSeed(seed), nil
}

// NewID returns a random key id for the jti claim.
func NewID() string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// Sign makes a key.
func Sign(priv ed25519.PrivateKey, kid string, c Claims) (string, error) {
	head, err := json.Marshal(map[string]string{"alg": "EdDSA", "typ": "JWT", "kid": kid})
	if err != nil {
		return "", err
	}
	body, err := json.Marshal(c)
	if err != nil {
		return "", err
	}
	signed := enc.EncodeToString(head) + "." + enc.EncodeToString(body)
	return signed + "." + enc.EncodeToString(ed25519.Sign(priv, []byte(signed))), nil
}
