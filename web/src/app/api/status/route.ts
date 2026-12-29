export const dynamic = 'force-dynamic';

import { hphApi, respond } from '../../../lib/hph';

export async function GET() {
  // `dth_url` comes from `hph` too: it reads NEXT_PUBLIC_DTH_URL at run time, so the setting also wins in an image that is already built
  return respond(await hphApi('status'));
}
