import Layout, { envHref } from "../../../components/Layout";
import { Alert, Badge, Button, Card, Loading, PageHead } from "../../../components/ui";
import { Link } from "../../../lib/nav";
import { envPath, useApi } from "../../../lib/api";

/** Sendly: email (SMS is coming soon) through the owner's own Sendly account. It is a mail provider, so it is set up where mail is: Mail → Delivery. */
export default function Sendly({ env }) {
  const setup = useApi(envPath(env, "/mail/config"));
  const delivery = `${envHref(env, "mail")}?section=delivery`;
  return (
    <Layout title="Sendly" crumbs={[<a key="i" href={envHref(env, "integrations")}>integrations</a>, "sendly"]}>
      <PageHead title="Sendly" description="Send this environment's email through your own Sendly account, with delivery, bounce and complaint reports coming back into Sent mail." actions={<Link href={delivery}><Button variant="primary">{setup.data?.provider === "sendly" ? "Manage in Mail" : "Connect Sendly"}</Button></Link>} />
      <div className="mx-auto flex w-full max-w-[920px] flex-col gap-4">
        <Loading state={setup}>
          {() => {
            const info = setup.data;
            const own = info.provider === "sendly";
            return (
              <>
                {own ? (
                  <Alert tone={info.sendly?.mode === "live" ? "ok" : "warn"}>
                    Mail goes out through your Sendly account with a <b>{info.sendly?.mode === "live" ? "live" : "test"}</b> key{info.sendly?.from ? <> as <b>{info.sendly.from}</b></> : null}.
                    {info.sendly?.mode !== "live" && <> A test key is accepted but never delivered.</>}
                  </Alert>
                ) : (
                  <Alert tone="info">
                    {info.provider === "pawabase"
                      ? <>This environment sends through <b>Pawabase mail</b>. Connect your own Sendly account to send from your own domain and have your own limits.</>
                      : <>This environment sends through its own SMTP provider. Connecting Sendly makes Sendly the default provider; the SMTP one stays saved.</>}
                  </Alert>
                )}
                <Card icon="mail" title="Where it is used" description="One setting, shown here and under Mail → Delivery.">
                  <ul className="m-0 flex list-none flex-col gap-2 p-0 text-ui leading-relaxed text-muted">
                    <li>Sign-in, verification, password reset and alert mail, and everything sent from templates, flows or the composer.</li>
                    <li>Delivered, bounced and complained messages appear under Mail → Sent mail once the webhook is set. {own && <Badge tone={info.sendly?.webhook ? "ok" : "warn"} dot>{info.sendly?.webhook ? "Webhook set" : "Webhook not set"}</Badge>}</li>
                    <li>Links in sign-in and reset mail are never rewritten, so they work exactly once as written.</li>
                    <li>Text messages (SMS), such as sign-in codes, are coming soon.</li>
                  </ul>
                </Card>
              </>
            );
          }}
        </Loading>
      </div>
    </Layout>
  );
}
