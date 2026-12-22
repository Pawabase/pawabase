import { Icon } from "./icons";
import google from "./provider-logos/google.svg";
import github from "./provider-logos/github.svg";
import microsoft from "./provider-logos/microsoft.svg";
import discord from "./provider-logos/discord.svg";
import gitlab from "./provider-logos/gitlab.svg";
import linkedin from "./provider-logos/linkedin.svg";
import slack from "./provider-logos/slack.svg";
import facebook from "./provider-logos/facebook.svg";
import twitch from "./provider-logos/twitch.svg";
import apple from "./provider-logos/apple.svg";
import okta from "./provider-logos/okta.svg";
import keycloak from "./provider-logos/keycloak.svg";
import openai from "./provider-logos/openai.svg";
import anthropic from "./provider-logos/anthropic.svg";
import gemini from "./provider-logos/gemini.svg";
import mistral from "./provider-logos/mistral.svg";
import groq from "./provider-logos/groq.svg";
import notion from "./provider-logos/notion.svg";
import duckduckgo from "./provider-logos/duckduckgo.svg";
import mcp from "./provider-logos/mcp.svg";
import linear from "./provider-logos/linear.svg";
import stripe from "./provider-logos/stripe.svg";
import supabase from "./provider-logos/supabase.svg";
import tavily from "./provider-logos/tavily.svg";
import huggingface from "./provider-logos/huggingface.svg";
import zapier from "./provider-logos/zapier.svg";
import neon from "./provider-logos/neon.svg";
import posthog from "./provider-logos/posthog.svg";
import apify from "./provider-logos/apify.svg";
import postman from "./provider-logos/postman.svg";
import monday from "./provider-logos/monday.svg";
import cloudflare from "./provider-logos/cloudflare.svg";
import airtable from "./provider-logos/airtable.svg";
import intercom from "./provider-logos/intercom.svg";
import shopify from "./provider-logos/shopify.svg";
import sentry from "./provider-logos/sentry.svg";
import atlassian from "./provider-logos/atlassian.svg";
import exa from "./provider-logos/exa.svg";
import firecrawl from "./provider-logos/firecrawl.svg";
import xai from "./provider-logos/xai.svg";
import x_ from "./provider-logos/x.svg";
import bachs from "./provider-logos/bachs.svg";
import sendly from "./provider-logos/sendly.png";
import resend from "./provider-logos/resend.svg";
import mailgun from "./provider-logos/mailgun.svg";
import gmail from "./provider-logos/gmail.svg";
import zoho from "./provider-logos/zoho.svg";
import brevo from "./provider-logos/brevo.svg";
import sendgrid from "./provider-logos/sendgrid.png";
import postmark from "./provider-logos/postmark.png";
import ses from "./provider-logos/ses.png";

const LOGOS = { bachs, sendly, resend, mailgun, gmail, zoho, brevo, sendgrid, postmark, ses, google, github, microsoft, discord, gitlab, linkedin, slack, facebook, twitch, apple, okta, keycloak, openai, anthropic, gemini, mistral, groq, notion, duckduckgo, mcp, linear, stripe, supabase, tavily, huggingface, zapier, neon, posthog, apify, postman, monday, cloudflare, airtable, intercom, shopify, sentry, atlassian, exa, firecrawl, xai, x: x_ };

/** The bundled mark's address, or nothing when there is none. */
export const logoUrl = (name) => LOGOS[name];

/** A locally bundled provider mark. Unknown and generic providers use a neutral icon. */
export function ProviderLogo({ name, size = 22 }) {
  const logo = LOGOS[name];
  return <span aria-hidden="true" className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-sm border border-[var(--color-line-strong)] bg-white p-2">
    {logo ? <img src={logo} alt="" width={size} height={size} className="max-h-full max-w-full object-contain" /> : <span className="text-[#1a1f27]"><Icon name="keys" size={size} /></span>}
  </span>;
}

/** An app's mark, or one of Studio's own icons for what isn't an app (a table, a flow, the web), on the same white tile. */
export function AppLogo({ name, icon = "link", size = 18, box = 34 }) {
  const logo = LOGOS[name];
  return (
    <span aria-hidden="true" className="inline-grid flex-none place-items-center rounded-control border border-line-strong bg-white text-[#1a1f27] [&_img]:block [&_img]:max-h-[60%] [&_img]:max-w-[60%] [&_img]:object-contain [&_svg]:text-[#2b313b]" style={{ width: box, height: box }}>
      {logo ? <img src={logo} alt="" width={size} height={size} /> : <Icon name={icon} size={size} />}
    </span>
  );
}
