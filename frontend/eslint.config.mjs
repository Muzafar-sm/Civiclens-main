import next from 'eslint-config-next/core-web-vitals';

const config = [
  { ignores: ['.next/**', 'next-env.d.ts'] },
  ...next,
  {
    rules: {
      // Pages here load their data in an effect on mount, which this rule rejects.
      'react-hooks/set-state-in-effect': 'off',
    },
  },
];

export default config;
