import { DynamicModule, Module } from '@nestjs/common';
import { ConfigModule, ConfigService } from '@nestjs/config';
import { MizanController } from './mizan.controller';
import { MizanEngineClient } from './mizan-engine.client';
import { ApiKeyGuard, ConsultationIdPipe, UserIdPipe } from './mizan.guards';
import { MIZAN_OPTIONS, resolveOptions } from './mizan.options';
import type { MizanOptions } from './mizan.options';

export interface MizanModuleOptions extends Partial<MizanOptions> {
  /**
   * true (default): serve the API's routes (/v1/...). false: only provide MizanEngineClient, to call Mizan
   * from your own controllers and services behind your own authentication.
   */
  routes?: boolean;
}

/**
 * Mizan in a Nest app. Settings come from the environment (MIZAN_ENGINE_URL, MIZAN_ENGINE_KEY, API_KEYS, ...,
 * see .env.example); any given here take precedence.
 *
 *   @Module({ imports: [ConfigModule.forRoot(), MizanModule.forRoot()] })            // the full API
 *   @Module({ imports: [ConfigModule.forRoot(), MizanModule.forRoot({ routes: false })] })  // the client only
 */
@Module({})
export class MizanModule {
  static forRoot(options: MizanModuleOptions = {}): DynamicModule {
    const { routes = true, ...overrides } = options;
    return {
      module: MizanModule,
      imports: [ConfigModule],
      providers: [
        {
          provide: MIZAN_OPTIONS,
          inject: [ConfigService],
          useFactory: (config: ConfigService) => resolveOptions(config, overrides),
        },
        MizanEngineClient,
        ApiKeyGuard,
        UserIdPipe,
        ConsultationIdPipe,
      ],
      controllers: routes ? [MizanController] : [],
      exports: [MizanEngineClient, MIZAN_OPTIONS],
    };
  }
}
