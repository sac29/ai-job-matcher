FROM node:24-alpine

WORKDIR /app

COPY package.json ./

# Install packages
RUN npm install --legacy-peer-deps

# Copy source code
COPY . .

EXPOSE 5173

# Run Vite dev server bound to 0.0.0.0
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
