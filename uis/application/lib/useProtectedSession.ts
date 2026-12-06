'use client';

import { useEffect, useState } from 'react';

/** Checks the browser session once a protected page is mounted. */
export function useProtectedSession(getAccessToken: () => string | null) {
	const [ready, setReady] = useState(false);

	useEffect(() => {
		let token: string | null;
		try {
			token = getAccessToken();
		} catch {
			token = null;
		}
		if (!token) {
			window.location.replace('/login');
			return;
		}
		setReady(true);
	}, [getAccessToken]);

	return ready;
}