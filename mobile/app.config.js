const { validateApiUrl } = require('./scripts/api-config');

module.exports = ({ config }) => {
  const access = process.env.PENSA_API_ACCESS || 'local';
  if (!['local', 'public'].includes(access)) throw new Error('PENSA_API_ACCESS must be local or public.');
  const local = access === 'local';
  const apiUrl = process.env.EXPO_PUBLIC_API_URL?.trim();
  if (apiUrl) validateApiUrl(apiUrl, access);
  if (process.env.EAS_BUILD === 'true' && !apiUrl) {
    throw new Error('Set EXPO_PUBLIC_API_URL in the selected Expo environment before building.');
  }

  return {
    ...config,
    ios: {
      ...config.ios,
      infoPlist: {
        ...config.ios?.infoPlist,
        ...(local ? {
          NSLocalNetworkUsageDescription: 'Connect to the Pensa test server on your Wi-Fi network.',
          NSAppTransportSecurity: { NSAllowsLocalNetworking: true },
        } : {}),
      },
    },
    plugins: [...(config.plugins || []), ['./plugins/withLocalNetwork', { enabled: local }]],
    extra: { ...config.extra, ...(apiUrl ? { apiUrl } : {}), apiAccess: access },
  };
};
