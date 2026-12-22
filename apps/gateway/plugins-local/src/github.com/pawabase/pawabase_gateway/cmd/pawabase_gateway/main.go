// Command pawabase_gateway makes key pairs, and signs API keys.
package main

import (
	"flag"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/pawabase/pawabase_gateway/keys"
)

const usage = `pawabase_gateway <command>

  keygen  -kid k1 -out acme.key        make a key pair; prints the public key for the edge
  sign    -key acme.key -kid k1 -role anon|service_role [-ttl 87600h] [-sub name] [-scopes a,b] [-rl 600]
`

func main() {
	if len(os.Args) < 2 {
		fmt.Print(usage)
		os.Exit(2)
	}
	var err error
	switch os.Args[1] {
	case "keygen":
		err = keygen(os.Args[2:])
	case "sign":
		err = sign(os.Args[2:])
	default:
		fmt.Print(usage)
		os.Exit(2)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "pawabase_gateway:", err)
		os.Exit(1)
	}
}

func keygen(args []string) error {
	fs := flag.NewFlagSet("keygen", flag.ExitOnError)
	kid := fs.String("kid", "k1", "key id")
	out := fs.String("out", "", "file for the private key (kept secret)")
	_ = fs.Parse(args)
	if *out == "" {
		return fmt.Errorf("-out is required")
	}
	if _, err := os.Stat(*out); err == nil {
		return fmt.Errorf("%s already exists; refusing to overwrite a private key", *out)
	}
	pub, priv, err := keys.Generate()
	if err != nil {
		return err
	}
	if err := os.WriteFile(*out, []byte(keys.EncodePrivate(priv)+"\n"), 0o600); err != nil {
		return err
	}
	fmt.Printf("%s:%s\n", *kid, keys.EncodePublic(pub))
	return nil
}

func sign(args []string) error {
	fs := flag.NewFlagSet("sign", flag.ExitOnError)
	file := fs.String("key", "", "private key file")
	kid := fs.String("kid", "k1", "key id")
	role := fs.String("role", "anon", "anon, service_role or your own")
	ttl := fs.Duration("ttl", 87600*time.Hour, "how long the key lives")
	sub := fs.String("sub", "", "what the key is for")
	scopes := fs.String("scopes", "", "comma-separated scopes")
	rl := fs.Int("rl", 0, "requests per minute (0 uses the edge default)")
	iss := fs.String("iss", "", "issuer")
	_ = fs.Parse(args)
	raw, err := os.ReadFile(*file)
	if err != nil {
		return err
	}
	priv, err := keys.DecodePrivate(string(raw))
	if err != nil {
		return err
	}
	c := keys.Claims{Iss: *iss, Sub: *sub, Jti: keys.NewID(), Role: *role, Exp: time.Now().Add(*ttl).Unix(), RL: *rl}
	if *scopes != "" {
		c.Scopes = strings.Split(*scopes, ",")
	}
	token, err := keys.Sign(priv, *kid, c)
	if err != nil {
		return err
	}
	fmt.Fprintf(os.Stderr, "id %s, role %s, expires %s\n", c.Jti, c.Role, time.Unix(c.Exp, 0).Format("2006-01-02"))
	fmt.Println(token)
	return nil
}
