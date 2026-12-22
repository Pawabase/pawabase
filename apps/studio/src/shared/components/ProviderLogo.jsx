import { Icon } from "@/shared/components/icons";
import google from "@/shared/assets/logos/google.svg";
import github from "@/shared/assets/logos/github.svg";
import microsoft from "@/shared/assets/logos/microsoft.svg";
import discord from "@/shared/assets/logos/discord.svg";
import gitlab from "@/shared/assets/logos/gitlab.svg";
import linkedin from "@/shared/assets/logos/linkedin.svg";
import slack from "@/shared/assets/logos/slack.svg";
import facebook from "@/shared/assets/logos/facebook.svg";
import twitch from "@/shared/assets/logos/twitch.svg";
import apple from "@/shared/assets/logos/apple.svg";
import okta from "@/shared/assets/logos/okta.svg";
import keycloak from "@/shared/assets/logos/keycloak.svg";
import openai from "@/shared/assets/logos/openai.svg";
import anthropic from "@/shared/assets/logos/anthropic.svg";
import gemini from "@/shared/assets/logos/gemini.svg";
import mistral from "@/shared/assets/logos/mistral.svg";
import groq from "@/shared/assets/logos/groq.svg";
import notion from "@/shared/assets/logos/notion.svg";
import duckduckgo from "@/shared/assets/logos/duckduckgo.svg";
import mcp from "@/shared/assets/logos/mcp.svg";
import linear from "@/shared/assets/logos/linear.svg";
import stripe from "@/shared/assets/logos/stripe.svg";
import supabase from "@/shared/assets/logos/supabase.svg";
import tavily from "@/shared/assets/logos/tavily.svg";
import huggingface from "@/shared/assets/logos/huggingface.svg";
import zapier from "@/shared/assets/logos/zapier.svg";
import neon from "@/shared/assets/logos/neon.svg";
import posthog from "@/shared/assets/logos/posthog.svg";
import apify from "@/shared/assets/logos/apify.svg";
import postman from "@/shared/assets/logos/postman.svg";
import monday from "@/shared/assets/logos/monday.svg";
import cloudflare from "@/shared/assets/logos/cloudflare.svg";
import airtable from "@/shared/assets/logos/airtable.svg";
import intercom from "@/shared/assets/logos/intercom.svg";
import shopify from "@/shared/assets/logos/shopify.svg";
import sentry from "@/shared/assets/logos/sentry.svg";
import atlassian from "@/shared/assets/logos/atlassian.svg";
import exa from "@/shared/assets/logos/exa.svg";
import firecrawl from "@/shared/assets/logos/firecrawl.svg";
import xai from "@/shared/assets/logos/xai.svg";
import x_ from "@/shared/assets/logos/x.svg";
import bachs from "@/shared/assets/logos/bachs.svg";
import sendly from "@/shared/assets/logos/sendly.png";
import resend from "@/shared/assets/logos/resend.svg";
import mailgun from "@/shared/assets/logos/mailgun.svg";
import gmail from "@/shared/assets/logos/gmail.svg";
import zoho from "@/shared/assets/logos/zoho.svg";
import brevo from "@/shared/assets/logos/brevo.svg";
import sendgrid from "@/shared/assets/logos/sendgrid.png";
import postmark from "@/shared/assets/logos/postmark.png";
import ses from "@/shared/assets/logos/ses.png";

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
