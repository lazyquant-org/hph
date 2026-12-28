export const dynamic = 'force-dynamic';

import { NextResponse } from 'next/server';
import { hphApi, respond } from '../../../lib/hph';

export async function GET() {
  const res = await hphApi('status');
  if (!res.ok) return respond(res);
  // NEXT_PUBLIC_* is read at run time (bracket access is not inlined at build time)
  const dthUrl = process.env['NEXT_PUBLIC_DTH_URL'] || process.env['NEXT_PUBLIC_DH_URL'] || 'http://dth.equitysi.local';
  return NextResponse.json({ ...(res.data as object), dth_url: dthUrl });
}
