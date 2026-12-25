import { Stack } from "@/features/analytics/Pane";
import DataApi from "@/features/analytics/services/DataApi";
import Flowrun from "@/features/analytics/services/Flowrun";
import MailTools from "@/features/analytics/services/MailTools";
import Realtime from "@/features/analytics/services/Realtime";
import SignIn from "@/features/analytics/services/SignIn";
import Storage from "@/features/analytics/services/Storage";
import { Costs, Verdict } from "@/features/analytics/services/visuals";

const PAGES = { tablo: DataApi, idhub: SignIn, storage_api: Storage, realtime: Realtime, flowrun: Flowrun, control: MailTools };

/** A service's page: one line on whether it is well, what is worth knowing about that service alone, then what it takes to run. */
export default function Service({ env, minutes, part: [key, label], onFind }) {
  const Page = PAGES[key];
  return (
    <Stack className="pt-2">
      <Verdict env={env} minutes={minutes} service={key} label={label} onFind={onFind} />
      <Page env={env} minutes={minutes} onFind={onFind} />
      <Costs env={env} minutes={minutes} service={key} />
    </Stack>
  );
}
