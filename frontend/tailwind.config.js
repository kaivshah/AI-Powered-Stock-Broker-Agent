/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx}",
    "./components/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        buy: "#059669",
        sell: "#DC2626",
        reduce: "#D97706",
        hold: "#6B7280",
      },
    },
  },
  plugins: [],
};
