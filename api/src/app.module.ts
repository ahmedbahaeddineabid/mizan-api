import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { MizanModule } from './mizan';

// ENV_FILE: the settings file to read ("" = none); default .env in this folder. The environment wins over it.
const envFile = process.env.ENV_FILE;

@Module({
  imports: [
    ConfigModule.forRoot({ isGlobal: true, ignoreEnvFile: envFile === '', envFilePath: envFile || '.env' }),
    MizanModule.forRoot(),
  ],
})
export class AppModule {}
