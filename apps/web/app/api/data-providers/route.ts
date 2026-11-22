import { NextResponse } from 'next/server';
import { getApiStorage } from '@/lib/api-auth';
import { dataService } from '@/lib/data-service-client';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/**
 * GET /api/data-providers?dataSource=cn.stock
 *
 * The data-service providers that can serve a data source, in routing order,
 * for the "Data Service" choice when adding a dataset. Proxied rather than
 * fetched from the browser because the data service sits behind a token the
 * browser must never hold.
 */
export async function GET(request: Request) {
  const authResult = await getApiStorage();
  if (!authResult.success) {
    return authResult.response;
  }

  const dataSource = new URL(request.url).searchParams.get('dataSource');
  if (!dataSource || !/^[a-z]+(\.[a-z]+)*$/.test(dataSource)) {
    return NextResponse.json(
      { error: 'Invalid input', message: 'dataSource is required, e.g. cn.stock' },
      { status: 400 }
    );
  }

  const response = await dataService.getSourceProviders(dataSource);
  if (!response.success || !response.data) {
    return NextResponse.json(
      {
        error: 'Failed to fetch providers',
        message: response.error?.message || 'Data service unavailable',
      },
      { status: 502 }
    );
  }

  return NextResponse.json({
    dataSource,
    providers: response.data.providers,
  });
}
