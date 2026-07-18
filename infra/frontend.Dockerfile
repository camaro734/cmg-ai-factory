# Imagen de DESARROLLO del frontend (con recarga automática).
FROM node:22-alpine

WORKDIR /app

COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install

COPY frontend/ ./

# La imagen node ya trae el usuario 'node' sin privilegios.
USER node

EXPOSE 3000
CMD ["npm", "run", "dev"]
